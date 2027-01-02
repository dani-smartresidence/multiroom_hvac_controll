"""Apartments in the portal: snapshots, the residents' and the admin's changes, the frost guard (see apartments.py)."""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta

from .apartments import (
    ACCESS, DEFAULT_MANUAL, HISTORY_MAX_DAYS, DEFAULT_PIN, GUARD_HYSTERESIS, MAX_TEMP, MIN_TEMP, MODES, ApartmentError, ApartmentStore,
    check_program, check_temp, decode_program, encode_program, history_series, mode_of, parse_until,
)
from .billing import unit_for_sensors, unit_month
from .ha import HAError
from .pins import PinStore
from .tokens import TokenStore

_LOGGER = logging.getLogger(__name__)
# Sensors the admin picks for the page: gas (kWh) and its cost (RON), today and this month.
GAS_KEYS = ("gas_today", "gas_month", "cost_today", "cost_month")
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

DP_PROGRAM, DP_LOCK, DP_FROST, DP_LOWER = 37, 40, 10, 26


def watch_key(apt_id: str) -> str:
    return "ap:" + apt_id


class ApartmentsMixin:
    """Mixed into Portal; uses its ha, states, tz, audit, broadcast, _notify and _check_rate."""

    def _init_apartments(self, paths, options) -> None:
        self.apartments = ApartmentStore(paths.apartments)
        self.apt_tokens = TokenStore(paths.apartment_tokens, readable=True)
        self.apt_pins = PinStore(paths.apartment_pins, self.apt_tokens, remember_hours=options.pin_remember_hours,
                                 max_attempts=options.pin_max_attempts, lockout_minutes=options.pin_lockout_minutes)
        self.apt_tokens.assign_readable({a: ("", self.apartments.data[a]["name"]) for a in self.apartments.ids()})

    # ------------------------------------------------------------------ lookups
    def apt_for_token(self, token: str) -> str | None:
        return self.apt_tokens.resolve(token, self.apartments.ids())

    def apt_url(self, apt_id: str) -> str:
        return f"{self.options.public_url}{self.options.base_path}/ap/{self.apt_tokens.token_for(apt_id)}"

    def _apt(self, apt_id: str) -> dict:
        apt = self.apartments.get(apt_id)
        if apt is None:
            raise KeyError(apt_id)
        return apt

    def apt_entities(self, apt_id: str) -> set[str]:
        apt = self.apartments.get(apt_id) or {}
        return {e for e in (apt.get("climate"), *(apt.get(k) for k in GAS_KEYS)) if e}

    def apt_on_state(self, entity_id: str) -> None:
        for apt_id in self.apartments.ids():
            if entity_id in self.apt_entities(apt_id):
                self.broadcast(watch_key(apt_id), {"type": "apartment", "apartment": self.apt_snapshot(apt_id)})

    def apt_billing_unit(self, apt_id: str) -> str | None:
        """The billing unit behind the apartment's gas sensors (sensor.facturare_<unit>_*), if the admin picked them."""
        apt = self._apt(apt_id)
        return unit_for_sensors(apt.get(k) for k in GAS_KEYS)

    async def apt_billing(self, apt_id: str, month: str | None, admin: bool = False) -> dict:
        """Gas and cost of one month (this one by default, or an earlier one) for the apartment's page."""
        apt = self._apt(apt_id)
        if not (apt.get("gas_enabled") or admin):
            raise PermissionError("gas")
        unit = self.apt_billing_unit(apt_id)
        if unit is None:
            raise ApartmentError("Consumul lunar nu e configurat pentru acest apartament.")
        current = datetime.now(self.tz).strftime("%Y-%m")
        if month and (not MONTH_RE.match(month) or month > current):
            raise ApartmentError("Lună invalidă.")
        return unit_month(await self.billing_report_cached(month or current), unit)

    async def apt_history(self, apt_id: str, start: str | None, end: str | None) -> dict:
        """The thermostat's room temperature, target and heating between start and end (ISO times, default the
        last 24 h), from HA's recorder: as far back as it keeps (HISTORY_MAX_DAYS at most)."""
        apt = self._apt(apt_id)
        now = datetime.now(self.tz)
        try:
            t1 = datetime.fromisoformat(end) if end else now
            t0 = datetime.fromisoformat(start) if start else t1 - timedelta(days=1)
        except ValueError as err:
            raise ApartmentError("Perioadă greșită.") from err
        t0 = t0 if t0.tzinfo else t0.replace(tzinfo=self.tz)
        t1 = min(t1 if t1.tzinfo else t1.replace(tzinfo=self.tz), now)
        t0 = max(t0, now - timedelta(days=HISTORY_MAX_DAYS))
        if t0 >= t1:
            raise ApartmentError("Începutul perioadei trebuie să fie înaintea sfârșitului.")
        res = await self.ha.call({
            "type": "history/history_during_period", "start_time": t0.isoformat(), "end_time": t1.isoformat(),
            "entity_ids": [apt["climate"]], "minimal_response": False, "no_attributes": False,
            "significant_changes_only": False, "include_start_time_state": True,
        }, timeout=90)
        rows = (res or {}).get(apt["climate"]) or []
        return history_series(rows, int(t0.timestamp() * 1000), int(t1.timestamp() * 1000))

    def _apt_changed(self, apt_id: str) -> None:
        self.broadcast(watch_key(apt_id), {"type": "apartment", "apartment": self.apt_snapshot(apt_id)})

    # ------------------------------------------------------------------ views
    def _gas(self, entity_id: str) -> dict | None:
        st = self.states.get(entity_id or "")
        if not st or st.get("state") in (None, "unknown", "unavailable"):
            return None
        try:
            value = round(float(st["state"]), 2)
        except (TypeError, ValueError):
            return None
        return {"value": value, "unit": (st.get("attributes") or {}).get("unit_of_measurement") or ""}

    def apt_snapshot(self, apt_id: str, admin: bool = False) -> dict:
        apt = self._apt(apt_id)
        st = self.states.get(apt.get("climate") or "") or {}
        attrs = st.get("attributes") or {}

        def num(v):
            return float(v) if isinstance(v, (int, float)) else None

        frost = float(apt.get("frost_temp") or 0)
        out = {
            "id": apt_id,
            "name": apt["name"],
            "connected": self.ha.connected.is_set(),
            "time_zone": str(self.tz),
            "available": bool(st) and st.get("state") not in ("unavailable", "unknown"),
            "hvac_mode": st.get("state"),
            "mode": mode_of(apt, st),
            # Manual = a fixed temperature: the thermostat's while it is on one, else the last one chosen.
            "manual_temp": num(attrs.get("temperature")) if mode_of(apt, st) == "manual" and num(attrs.get("temperature")) is not None
                           else float(apt.get("manual_temp") or DEFAULT_MANUAL),
            "heating": attrs.get("hvac_action") == "heating",
            "current": num(attrs.get("current_temperature")),
            "target": num(attrs.get("temperature")),
            "min": max(MIN_TEMP, frost),
            "max": MAX_TEMP,
            "step": 0.5,
            "frost_temp": frost,
            "comfort_temp": apt.get("comfort_temp"),
            "away_temp": apt.get("away_temp"),
            "away_until": apt.get("away_until"),
            "guard": bool(apt.get("guard")),
            "program": apt.get("program"),
            "program_at": apt.get("program_at"),
            "child_lock": bool(apt.get("child_lock")),
            "view_only": apt.get("access") == "view",
            "default_language": self.options.default_language,
            "help_text": self.options.help_text,
            "gas": None,
        }
        if apt.get("gas_enabled") or admin:
            out["gas"] = {"today": self._gas(apt.get("gas_today")), "month": self._gas(apt.get("gas_month")),
                          "cost_today": self._gas(apt.get("cost_today")), "cost_month": self._gas(apt.get("cost_month")),
                          "months": unit_for_sensors(apt.get(k) for k in GAS_KEYS) is not None}
        if admin:
            out.update(climate=apt.get("climate"), tuya_id=apt.get("tuya_id"), access=apt.get("access", "on"),
                       gas_enabled=bool(apt.get("gas_enabled")), gas_today=apt.get("gas_today") or "",
                       gas_month=apt.get("gas_month") or "", cost_today=apt.get("cost_today") or "",
                       cost_month=apt.get("cost_month") or "", url=self.apt_url(apt_id),
                       code_kind=self.apt_tokens.kind(apt_id), pin_enabled=self.apt_pins.enabled(apt_id),
                       open_pages=self.watcher_count(watch_key(apt_id)))
        return out

    def apt_list(self) -> list[dict]:
        return [self.apt_snapshot(a, admin=True) for a in self.apartments.ids()]

    # ------------------------------------------------------------------ admin: setup
    async def _tuya_id_of(self, climate: str) -> str:
        """Local Tuya's unique ids are local_<device id>_<dp>: the device id for localtuya.set_dp."""
        try:
            entry = await self.ha.call({"type": "config/entity_registry/get", "entity_id": climate})
        except HAError:
            return ""
        uid = str((entry or {}).get("unique_id") or "")
        parts = uid.split("_")
        return parts[1] if len(parts) >= 3 and parts[0] == "local" else ""

    async def apt_create(self, name: str, climate: str, tuya_id: str = "") -> str:
        name, climate = (name or "").strip(), (climate or "").strip()
        if not name:
            raise ApartmentError("Scrie numele apartamentului.")
        if not climate.startswith("climate."):
            raise ApartmentError("Alege termostatul apartamentului (o entitate climate.*).")
        tuya_id = (tuya_id or "").strip() or await self._tuya_id_of(climate)
        apt_id = self.apartments.add(name, climate, tuya_id)
        self.apt_tokens.assign_readable({apt_id: ("", name)})
        self.apt_pins.set_pin(apt_id, DEFAULT_PIN)
        self.audit.write(room="ap:" + apt_id, action="apartment_added", new=name, entity=climate, client="admin")
        return apt_id

    async def apt_settings(self, apt_id: str, data: dict) -> dict:
        """Admin: name, thermostat, Tuya id, frost point, access, gas sensors and their visibility."""
        apt = self._apt(apt_id)
        changes: dict = {}
        for key in ("name", "climate", "tuya_id", *GAS_KEYS):
            if key in data:
                changes[key] = str(data[key] or "").strip()
        if "name" in changes and not changes["name"]:
            raise ApartmentError("Numele nu poate fi gol.")
        if "climate" in changes and not changes["climate"].startswith("climate."):
            raise ApartmentError("Termostatul trebuie să fie o entitate climate.*.")
        if "access" in data:
            if data["access"] not in ACCESS:
                raise ApartmentError("Acces necunoscut.")
            changes["access"] = data["access"]
        if "gas_enabled" in data:
            changes["gas_enabled"] = bool(data["gas_enabled"])
        if "frost_temp" in data:
            frost = check_temp(data["frost_temp"], MIN_TEMP)
            if frost > 15:
                raise ApartmentError("Pragul de îngheț poate fi cel mult 15 °C.")
            changes["frost_temp"] = frost
            # Comfort, away and the program may not go under it any more.
            changes["comfort_temp"] = max(float(apt.get("comfort_temp") or frost), frost)
            changes["away_temp"] = max(float(apt.get("away_temp") or frost), frost)
            program = [[[s, max(float(t), frost)] for s, t in day] for day in apt.get("program") or []]
            if program != apt.get("program"):
                changes["program"] = program
        before = {k: apt.get(k) for k in changes}
        self.apartments.update(apt_id, **changes)
        self.audit.write(room="ap:" + apt_id, action="apartment_settings", client="admin",
                         **{k: v for k, v in changes.items() if before.get(k) != v and k != "program"})
        if "frost_temp" in changes:
            await self._apply_frost(apt_id)
            if "program" in changes:
                await self._write_program(apt_id)
            st = self.states.get(self._apt(apt_id)["climate"]) or {}
            target = (st.get("attributes") or {}).get("temperature")
            if st.get("state") not in (None, "off", "unavailable") and isinstance(target, (int, float)) and target < changes["frost_temp"]:
                await self.ha.call_service("climate", "set_temperature", {"temperature": changes["frost_temp"]},
                                           entity_id=self._apt(apt_id)["climate"])
        if "access" in changes and changes["access"] != before.get("access"):
            self.broadcast(watch_key(apt_id), {"type": "reload"})
        self._apt_changed(apt_id)
        return self.apt_snapshot(apt_id, admin=True)

    def apt_delete(self, apt_id: str) -> None:
        apt = self._apt(apt_id)
        self.apartments.remove(apt_id)
        self.apt_pins.set_pin(apt_id, None)
        self.audit.write(room="ap:" + apt_id, action="apartment_removed", new=apt["name"], client="admin")
        self.broadcast(watch_key(apt_id), {"type": "reload"})

    def apt_set_pin(self, apt_id: str, pin: str | None) -> None:
        self._apt(apt_id)
        self.apt_pins.set_pin(apt_id, pin)
        self.audit.write(room="ap:" + apt_id, action="pin_set" if pin else "pin_removed", client="admin")
        self.broadcast(watch_key(apt_id), {"type": "reload"})

    def apt_rotate(self, apt_id: str, code: str | None = None, readable: bool = False) -> str:
        apt = self._apt(apt_id)
        if readable:
            token = self.apt_tokens.use_readable(apt_id, "", apt["name"])
        elif code:
            token = self.apt_tokens.set_custom(apt_id, code, self.apartments.ids())
        else:
            token = self.apt_tokens.rotate(apt_id)
        self.audit.write(room="ap:" + apt_id, action="code_custom" if code else "rotate_token", client="admin")
        self.broadcast(watch_key(apt_id), {"type": "reload"})
        return token

    async def _set_dp(self, apt_id: str, dp: int, value) -> None:
        tuya_id = self._apt(apt_id).get("tuya_id")
        if not tuya_id:
            raise ApartmentError("Lipsește ID-ul Tuya al termostatului (Admin → Apartamente → Setări).")
        await self.ha.call_service("localtuya", "set_dp", {"device_id": tuya_id, "dp": dp, "value": value})

    async def _apply_frost(self, apt_id: str) -> None:
        """The thermostat's own lowest settable temperature (dp 26, x10) and anti-freeze (dp 10)."""
        frost = float(self._apt(apt_id)["frost_temp"])
        try:
            await self._set_dp(apt_id, DP_LOWER, int(round(frost * 10)))
            await self._set_dp(apt_id, DP_FROST, True)
        except (ApartmentError, HAError) as err:
            _LOGGER.warning("Cannot write the frost point of %s: %s", apt_id, err)

    async def _write_program(self, apt_id: str) -> None:
        apt = self._apt(apt_id)
        await self._set_dp(apt_id, DP_PROGRAM, encode_program(apt["program"]))
        self.apartments.update(apt_id, program_at=datetime.now(self.tz).isoformat())

    # ------------------------------------------------------------------ residents and admin: the thermostat
    async def apt_action(self, apt_id: str, data: dict, client: str, admin: bool = False) -> dict:
        apt = self._apt(apt_id)
        if admin:
            return await self._apt_do(apt_id, apt, data, client, admin)
        if apt.get("access", "on") != "on":
            raise PermissionError(apt.get("access"))
        key = watch_key(apt_id)
        before = self._last_change.get(key)
        self._check_rate(key, client)
        try:
            return await self._apt_do(apt_id, apt, data, client, admin)
        except ApartmentError:
            # A change refused as invalid does not use up the resident's next change.
            if before is None:
                self._last_change.pop(key, None)
            else:
                self._last_change[key] = before
            if self._client_changes[client]:
                self._client_changes[client].pop()
            raise

    async def _apt_do(self, apt_id: str, apt: dict, data: dict, client: str, admin: bool) -> dict:
        climate = apt["climate"]
        frost = float(apt.get("frost_temp") or MIN_TEMP)
        action = data.get("action")
        who = "admin" if admin else "resident"
        if action == "temperature":
            t = check_temp(data.get("temperature"), frost)
            st = self.states.get(climate) or {}
            svc = {"temperature": t}
            if st.get("state") == "off":
                svc["hvac_mode"] = "heat"
            await self.ha.call_service("climate", "set_temperature", svc, entity_id=climate)
            self.apartments.update(apt_id, intent=None, away_until=None, guard=False, manual_temp=t)
            self.audit.write(room="ap:" + apt_id, action="set_temperature", new=t, client=client, by=who)
        elif action == "mode":
            mode = data.get("mode")
            if mode not in MODES:
                raise ApartmentError("Mod necunoscut.")
            changes: dict = {"intent": mode, "intent_at": time.time(), "away_until": None, "guard": False}
            cur = self.states.get(climate) or {}
            if mode_of(apt, cur) == "manual" and (cur.get("attributes") or {}).get("temperature") is not None:
                changes["manual_temp"] = float(cur["attributes"]["temperature"])  # kept for the Manual button
            if mode == "program":
                await self.ha.call_service("climate", "set_hvac_mode", {"hvac_mode": "auto"}, entity_id=climate)
            elif mode == "off":
                await self.ha.call_service("climate", "set_hvac_mode", {"hvac_mode": "off"}, entity_id=climate)
            else:
                if data.get("temperature") is not None:
                    changes[f"{mode}_temp"] = check_temp(data["temperature"], frost)
                temp = changes.get(f"{mode}_temp", apt.get(f"{mode}_temp"))
                if temp is None:  # manual, never chosen
                    temp = DEFAULT_MANUAL
                temp = check_temp(temp, frost)
                if mode == "away":
                    until = parse_until(data.get("until"), self.tz)
                    if until and until <= datetime.now(self.tz):
                        raise ApartmentError("Data de întoarcere trebuie să fie în viitor.")
                    changes["away_until"] = until.isoformat() if until else None
                await self.ha.call_service("climate", "set_hvac_mode", {"hvac_mode": "heat"}, entity_id=climate)
                await self.ha.call_service("climate", "set_temperature", {"temperature": temp}, entity_id=climate)
            self.apartments.update(apt_id, **changes)
            self.audit.write(room="ap:" + apt_id, action="apartment_mode", new=mode, until=changes.get("away_until"),
                             client=client, by=who)
        elif action == "presets":
            changes = {}
            for key in ("comfort_temp", "away_temp"):
                if data.get(key) is not None:
                    changes[key] = check_temp(data[key], frost)
            self.apartments.update(apt_id, **changes)
            mode = mode_of(apt, self.states.get(climate))
            if mode in ("comfort", "away") and f"{mode}_temp" in changes:
                await self.ha.call_service("climate", "set_temperature", {"temperature": changes[f"{mode}_temp"]}, entity_id=climate)
            self.audit.write(room="ap:" + apt_id, action="apartment_presets", client=client, by=who, **changes)
        elif action == "program":
            program = check_program(data.get("program"), frost)
            self.apartments.update(apt_id, program=program)
            await self._write_program(apt_id)
            self.audit.write(room="ap:" + apt_id, action="apartment_program", client=client, by=who)
        elif action == "child_lock":
            value = bool(data.get("value"))
            await self._set_dp(apt_id, DP_LOCK, value)
            self.apartments.update(apt_id, child_lock=value)
            self.audit.write(room="ap:" + apt_id, action="apartment_child_lock", new=value, client=client, by=who)
        else:
            raise ApartmentError("Acțiune necunoscută.")
        snap = self.apt_snapshot(apt_id, admin=admin)
        self._apt_changed(apt_id)
        return snap

    async def apt_read_program(self, apt_id: str, value: str) -> dict:
        """Admin: take a program read from the thermostat (base64 of dp 37) as the apartment's program."""
        self.apartments.update(apt_id, program=decode_program(value))
        self._apt_changed(apt_id)
        return self.apt_snapshot(apt_id, admin=True)

    # ------------------------------------------------------------------ every minute
    async def apartments_tick(self, now: datetime | None = None) -> None:
        """Away ends at its time (back to the program); the frost guard switches heating on below the frost point."""
        now = now or datetime.now(self.tz)
        for apt_id in self.apartments.ids():
            apt = self._apt(apt_id)
            climate = apt.get("climate")
            st = self.states.get(climate or "") or {}
            if st.get("state") in (None, "unavailable", "unknown"):
                continue
            attrs = st.get("attributes") or {}
            try:
                until = parse_until(apt.get("away_until"), self.tz)
                if until and now >= until:
                    await self.ha.call_service("climate", "set_hvac_mode", {"hvac_mode": "auto"}, entity_id=climate)
                    self.apartments.update(apt_id, intent=None, away_until=None)
                    self.audit.write(room="ap:" + apt_id, action="apartment_mode", new="program", reason="away_end", client="timer")
                    self._apt_changed(apt_id)
                    continue
                frost = float(apt.get("frost_temp") or 0)
                cur = attrs.get("current_temperature")
                if not isinstance(cur, (int, float)):
                    continue
                target = attrs.get("temperature")
                if cur < frost and (st.get("state") == "off" or (isinstance(target, (int, float)) and target < frost)):
                    await self.ha.call_service("climate", "set_hvac_mode", {"hvac_mode": "heat"}, entity_id=climate)
                    await self.ha.call_service("climate", "set_temperature", {"temperature": frost}, entity_id=climate)
                    was_off = st.get("state") == "off"
                    self.apartments.update(apt_id, guard=was_off or bool(apt.get("guard")), intent=None)
                    self.audit.write(room="ap:" + apt_id, action="frost_guard", new=frost, old=cur, client="controller")
                    await self._notify(f"apt_frost_{apt_id}", f"{apt['name']}: protecție la îngheț",
                                       f"{apt['name']} are {cur:.1f} °C, sub pragul de îngheț de {frost:.1f} °C. "
                                       f"Am pornit încălzirea la {frost:.1f} °C.", cooldown_s=6 * 3600, now=now.timestamp())
                    self._apt_changed(apt_id)
                elif apt.get("guard") and cur >= frost + GUARD_HYSTERESIS:
                    # Warm again: back to the resident's "off".
                    await self.ha.call_service("climate", "set_hvac_mode", {"hvac_mode": "off"}, entity_id=climate)
                    self.apartments.update(apt_id, guard=False)
                    self.audit.write(room="ap:" + apt_id, action="frost_guard_end", new=cur, client="controller")
                    self._apt_changed(apt_id)
            except (HAError, ApartmentError) as err:
                _LOGGER.warning("Apartment %s: %s", apt_id, err)
