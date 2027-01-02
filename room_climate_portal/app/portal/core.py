"""The portal: keeps the room map, HA state cache and schedules, and fans updates out."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .apartment_portal import ApartmentsMixin
from .audit import AuditLog, actor_fields
from .config import Options, Paths
from .controller import (
    CLOSED_PRESET, COMMANDING, HEARTBEAT_ENTITY, THERMOSTAT_MODES, OPEN_PRESET, PAUSE_RESUME_DROP, ControlStore, Decision, decide_circuit, event_target,
    experiment_step, room_need,
)
from .billing import build_report, fetch_daily, fetch_months, month_bounds, months_until, unit_sensors
from .datalog import DataLog
from .ha import HAClient, HAError
from .pins import PinStore
from .holds import DefaultsStore, HoldError, HoldStore, parse_hhmm
from .linked import LinkedStore, derive as derive_linked, matches as linked_matches
from .model import Candidate, CircuitPlan, coast_minutes, fit_models, model_for, plan_circuits, setback_floor
from .rooms import FINE_STEP, Room, _entity_area, clamp_setpoint, discover, load_overrides
from .schedule import build_events, next_precondition
from .sessions import SessionTracker, room_key
from .tokens import TokenStore
from .topology import DEFAULT_BOILERS, RENAMED_CIRCUITS, Boiler, Topology, is_circuit_open, is_valve_open, room_temperature

_LOGGER = logging.getLogger(__name__)

SCHEDULE_REFRESH_S = 300
UNREADABLE = ("unavailable", "unknown")  # calendar states in which get_events has nothing to say
DATALOG_INTERVAL_S = 60
PRUNE_INTERVAL_S = 86400
MODEL_SESSIONS = 5000
FORECAST_REFRESH_S = 1800
SWITCH_CONFIRM_S = 300
BILLING_CACHE_S = 300
BILLING_PUBLISH_S = 300  # sensor.facturare_* (HA statistics are hourly, so more often gains nothing)
EVENT_GONE_MINUTES = 15  # a running event missing from its calendar this long counts as deleted
HEAT_STOP_MINUTES = 20  # a room counts as stopped after this long without a reason to heat
MAINTAIN_MIN, MAINTAIN_MAX = 5.0, 25.0
REASON_RO = {"preheat": "preîncălzire", "event": "eveniment", "event_no_sensor": "eveniment fără senzor", "setback": "temperatura minimă",
             "maintain": "Eco", "manual": "încălzire manuală",
             "coast": "oprire anticipată"}
MAX_LEAD_MINUTES = 600
DEFAULT_LEAD_MINUTES = 120
DEFAULT_PRINT_CAPTION = "Termostat"  # printed after the room code: "P01 - Termostat"
MAX_CAPTION_LEN = 80
ALL_ROOMS = "*"  # room_settings key for values that apply to every room
REGISTRY_EVENTS = (
    "area_registry_updated",
    "entity_registry_updated",
    "device_registry_updated",
    "label_registry_updated",
    "floor_registry_updated",
)


def _float(value) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def modes_of(attrs: dict) -> list:
    return attrs.get("hvac_modes") or []


def room_id_has_schedule(schedules: dict, room_id: str) -> bool:
    """True once the room's calendar was read, so a missing event really was removed."""
    return room_id in schedules


class RateLimited(Exception):
    pass


class Portal(ApartmentsMixin):
    def __init__(self, options: Options, paths: Paths, ha: HAClient):
        self.options = options
        self.paths = paths
        self.ha = ha
        self.tokens = TokenStore(paths.tokens, readable=options.readable_codes)
        self.audit = AuditLog(paths.audit)
        self.pins = PinStore(
            paths.pins,
            self.tokens,
            remember_hours=options.pin_remember_hours,
            max_attempts=options.pin_max_attempts,
            lockout_minutes=options.pin_lockout_minutes,
        )
        self.rooms: dict[str, Room] = {}
        self.states: dict[str, dict] = {}
        self.schedules: dict[str, list[dict]] = {}  # each room's events: its calendar's plus the linked ones (linked.py)
        self._calendar_events: dict[str, list[dict]] = {}  # each room's events from its own calendar
        self.tz = ZoneInfo("UTC")
        self._watchers: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self._entity_rooms: dict[str, set[str]] = {}
        self._last_change: dict[str, float] = {}
        self._client_changes: dict[str, deque] = defaultdict(deque)
        self._rediscover_task: asyncio.Task | None = None
        self._schedule_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._published: dict[str, tuple] = {}
        self.ready = False
        self.holds = HoldStore(paths.holds)
        self.defaults = DefaultsStore(paths.defaults)
        self.access = DefaultsStore(paths.access)  # {room: {"view_only": bool}}
        self.room_settings = DefaultsStore(paths.room_settings)  # {room: {"lead_minutes": int}}
        self.pauses = DefaultsStore(paths.pauses)  # {room: pause of the running event, see pause_for}
        self.heat_causes = DefaultsStore(paths.heat_causes)  # {room: why it heats now, see _track_heat_causes}
        self._running_events: dict[tuple, dict] = {}  # (room, start, summary) -> event, while it heats
        self._blocked_closed: set[str] = set()  # circuits of blocked boilers seen closed (opening again = from outside)
        self._blocked_off: set[str] = set()  # rooms of blocked boilers whose thermostat was seen off (on again = from outside)
        self._event_targets: dict[tuple, float] = {}
        self._missing_events: dict[tuple, datetime] = {}  # running events missing from their calendar, since when  # (room, start, summary) -> target set on the thermostat
        self.topology = Topology(paths.topology)
        self.datalog = DataLog(paths.heating_db)
        self.datalog.rename_circuits(RENAMED_CIRCUITS)
        self._billing_months: tuple[float, list[str]] = (0.0, [])
        self._billing_cache: dict[str, tuple[float, dict]] = {}  # month -> (at, report), for the residents' pages  # (fetched at, months with statistics)
        self._entity_names: dict[str, str] = {}  # names set by the user in the entity registry
        self.sessions = SessionTracker(self.datalog, self.topology, options.default_target_temp)
        self._plant_index: dict[str, list[tuple[str, str | None]]] = {}  # entity -> [(kind, room/circuit)]
        self.models = fit_models(self.datalog.sessions(limit=MODEL_SESSIONS))
        self.control = ControlStore(paths.control)
        self.sessions.note_for = self.control.experiment_note
        self.decisions: dict[str, Decision] = {}
        self.floors: list[dict] = []  # HA floors, for the boilers' floor choice
        self._sensor_exclude: set[str] = set()
        self.room_leads: dict[str, int] = {}  # estimated lead (min) for each room's next event
        self.forecast: list[tuple[int, float]] = []  # hourly outdoor forecast (epoch s, °C)
        self._forecast_at = 0.0
        self._preheat: dict[str, dict] = {}  # circuit -> preheat plan, frozen when the circuit opened for it
        self._pending_switch: dict[str, tuple[str, int]] = {}  # circuit -> (preset sent, when)
        self._notified: dict[str, float] = {}
        self.linked = LinkedStore(paths.linked)
        self._init_apartments(paths, options)
        ha.on_connect = self._on_connect
        ha.on_disconnect = self._on_disconnect

    # ------------------------------------------------------------------ HA sync
    async def _on_connect(self) -> None:
        config = await self.ha.call({"type": "get_config"})
        try:
            self.tz = ZoneInfo(config.get("time_zone") or "UTC")
        except Exception:  # noqa: BLE001
            self.tz = ZoneInfo("UTC")
        await self.ha.subscribe_events("state_changed", self._on_state_changed)
        for ev in REGISTRY_EVENTS:
            try:
                await self.ha.subscribe_events(ev, self._on_registry_changed)
            except HAError as err:
                _LOGGER.debug("Cannot subscribe to %s: %s", ev, err)
        states = await self.ha.call({"type": "get_states"})
        self.states = {s["entity_id"]: s for s in states}
        await self.rediscover()
        self._published.clear()
        await self.refresh_all_schedules()
        self.broadcast_all({"type": "connection", "connected": True})

    def _on_disconnect(self) -> None:
        self.broadcast_all({"type": "connection", "connected": False})

    async def rediscover(self) -> None:
        async def lst(kind: str) -> list[dict]:
            try:
                return await self.ha.call({"type": f"config/{kind}_registry/list"})
            except HAError as err:
                _LOGGER.warning("Cannot list %s registry: %s", kind, err)
                return []

        areas, floors, entities, devices = await asyncio.gather(
            lst("area"), lst("floor"), lst("entity"), lst("device")
        )
        self.rooms = discover(
            areas=areas,
            floors=floors,
            entities=entities,
            devices=devices,
            states=self.states,
            overrides=load_overrides(self.paths.rooms_override),
            options=self.options,
        )
        self.tokens.assign_readable({r.id: (r.subtitle, r.name) for r in self.rooms.values()})
        index: dict[str, set[str]] = defaultdict(set)
        for room in self.rooms.values():
            for ent in room.entities:
                index[ent].add(room.id)
        if self.options.outdoor_sensor:
            index[self.options.outdoor_sensor].update(self.rooms)
        self._entity_rooms = dict(index)
        self._entity_names = {e["entity_id"]: e["name"] for e in entities if e.get("name")}
        members: dict[str, list[str]] = defaultdict(list)
        dev_by_id = {d["id"]: d for d in devices}
        for entry in entities:
            area = None if entry.get("disabled_by") else _entity_area(entry, dev_by_id)
            if area:
                members[area].append(entry["entity_id"])
        # A boiler's own sensors (flow, return, setpoint) sit in some rooms' Areas: never a room temperature.
        circuits = set(self.topology.circuits) | {c for b in DEFAULT_BOILERS for c in b["circuits"]}
        boiler_devices = {e.get("device_id") for e in entities if e["entity_id"] in circuits and e.get("device_id")}
        exclude = {e["entity_id"] for e in entities if e.get("device_id") in boiler_devices}
        if self.options.outdoor_sensor:
            exclude.add(self.options.outdoor_sensor)
        self._sensor_exclude = exclude
        self.floors = [{"id": f["floor_id"], "name": f.get("name") or f["floor_id"]} for f in floors]
        self.topology.refresh(self.rooms, members, self.states, frozenset(exclude))
        self._index_plant()
        self.ready = True
        _LOGGER.info("Discovered %d rooms", len(self.rooms))
        for room in self.rooms.values():
            if room.issues:
                _LOGGER.warning("Room %s: %s", room.id, "; ".join(room.issues))

    def _on_registry_changed(self, _event: dict) -> None:
        # Debounce bursts of registry events into one rediscovery.
        if self._rediscover_task and not self._rediscover_task.done():
            self._rediscover_task.cancel()

        async def later():
            await asyncio.sleep(2)
            await self.rediscover()
            await self.refresh_all_schedules()
            for rid in self.rooms:
                self.broadcast(rid, {"type": "room", "room": self.snapshot(rid)})

        self._rediscover_task = asyncio.create_task(later())

    async def _on_state_changed(self, event: dict) -> None:
        data = event.get("data") or {}
        entity_id = data.get("entity_id")
        new = data.get("new_state")
        if not entity_id:
            return
        if new is None:
            self.states.pop(entity_id, None)
        else:
            self.states[entity_id] = new
        self.apt_on_state(entity_id)
        for rid in self._entity_rooms.get(entity_id, ()):
            room = self.rooms.get(rid)
            if room is None:
                continue
            if entity_id == room.calendar:
                asyncio.create_task(self.refresh_schedule(rid))
            else:
                self.broadcast(rid, {"type": "room", "room": self.snapshot(rid)})
        if entity_id in self._plant_index:
            try:
                self._log_entity(entity_id, int(time.time()))
            except Exception:  # noqa: BLE001  logging must never break the portal
                _LOGGER.exception("Cannot log %s", entity_id)

    # -------------------------------------------------------------- plant + log
    def _index_plant(self) -> None:
        index: dict[str, list[tuple[str, str | None]]] = defaultdict(list)
        for circuit in self.topology.circuits:
            index[circuit].append(("circuit", circuit))
        for link in self.topology.links.values():
            if link.valve:
                index[link.valve].append(("valve", link.room_id))
            if link.temperature:
                index[link.temperature].append(("temp", link.room_id))
        if self.options.outdoor_sensor:
            index[self.options.outdoor_sensor].append(("outdoor", None))
        self._plant_index = dict(index)

    def _log_entity(self, entity_id: str, ts: int) -> None:
        state = self.states.get(entity_id)
        attrs = (state or {}).get("attributes") or {}
        for kind, ref in self._plant_index.get(entity_id, ()):
            if kind == "circuit":
                is_open = is_circuit_open(state)
                self.datalog.record(f"circuit:{ref}:on", 1.0 if is_open else 0.0, ts)
                self.datalog.record(f"circuit:{ref}:heat_request", _float(attrs.get("heat_request")), ts)
                self.datalog.record(f"circuit:{ref}:target", _float(attrs.get("temperature")), ts)
                boiler = self.topology.boiler_of_circuit(ref)
                n_open = len(self.topology.open_circuits(boiler.id, self.states)) if boiler else int(is_open)
                last = self.decisions.get(ref)
                self.sessions.observe(ref, is_open, ts, n_open, last.reason if last else None)
            elif kind == "valve":
                self.datalog.record(f"valve:{entity_id}", 1.0 if is_valve_open(state) else 0.0, ts)
            elif kind == "temp":
                self.datalog.record(room_key(ref), room_temperature(self.topology.link(ref), self.states), ts)
            elif kind == "outdoor":
                self.datalog.record("outdoor", _float((state or {}).get("state")), ts)

    def sample_plant(self, ts: int | None = None) -> None:
        """Log every plant entity now; unchanged values are written only as a heartbeat."""
        ts = int(ts if ts is not None else time.time())
        for entity_id in list(self._plant_index):
            self._log_entity(entity_id, ts)

    async def billing_report(self, month: str | None = None) -> dict:
        """The bill of a month (default: this month) from HA's long-term statistics. Raises HAError."""
        now = datetime.now(self.tz)
        current = now.strftime("%Y-%m")
        month = month or current
        start, end = month_bounds(month, self.tz)
        daily = await fetch_daily(self.ha, start, end, self.tz)
        fetched, months = self._billing_months
        if time.time() - fetched > 3600:
            months = await fetch_months(self.ha, self.tz, months_until(now))
            self._billing_months = (time.time(), months)
        return build_report(month, daily, self.states, months, current)

    async def billing_report_cached(self, month: str | None = None) -> dict:
        """billing_report, reused for BILLING_CACHE_S (residents' pages: many views, the same statistics)."""
        month = month or datetime.now(self.tz).strftime("%Y-%m")
        at, report = self._billing_cache.get(month, (0.0, None))
        if report is None or time.time() - at > BILLING_CACHE_S:
            report = await self.billing_report(month)
            self._billing_cache = {m: v for m, v in self._billing_cache.items() if time.time() - v[0] <= BILLING_CACHE_S}
            self._billing_cache[month] = (time.time(), report)
        return report

    async def billing_loop(self) -> None:
        """Every 5 min: publish this month's gas and cost per unit as HA sensors (sensor.facturare_*)."""
        delay = 30  # soon after start, then every BILLING_PUBLISH_S
        while True:
            await asyncio.sleep(delay)
            delay = BILLING_PUBLISH_S
            if not self.ready:
                continue
            try:
                now = datetime.now(self.tz)
                report = await self.billing_report()
                month_start, _ = month_bounds(report["month"], self.tz)
                day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
                for entity_id, state, attrs in unit_sensors(report, now.strftime("%Y-%m-%d"),
                                                            month_start.isoformat(), day_start.isoformat()):
                    key = (state, tuple(sorted((k, str(v)) for k, v in attrs.items())))
                    if self._published.get(entity_id) != key:
                        await self.ha.set_state(entity_id, state, attrs)
                        self._published[entity_id] = key
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Cannot publish the billing sensors: %s", err)

    async def datalog_loop(self) -> None:
        last_prune = 0.0
        while True:
            await asyncio.sleep(DATALOG_INTERVAL_S)
            if not (self.ha.connected.is_set() and self.ready):
                continue
            try:
                await self.log_tick()
                if time.time() - last_prune > PRUNE_INTERVAL_S:
                    last_prune = time.time()
                    await asyncio.to_thread(self.datalog.prune)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Data log failed")

    async def log_tick(self, now: int | None = None) -> list[int]:
        now = int(now if now is not None else time.time())
        self.sample_plant(now)
        runs = self.sessions.take_done(now)
        await self.datalog.flush()
        ids = await asyncio.to_thread(self.sessions.finalize, runs) if runs else []
        if ids or not any(self.models):
            rows = await asyncio.to_thread(self.datalog.sessions, MODEL_SESSIONS)
            self.models = fit_models(rows)
        await self._refresh_forecast(now)
        estimates = self.estimates(now)
        await asyncio.to_thread(self._save_estimates, estimates, now)
        await self._apply_leads()
        await self.control_tick(estimates, now)
        await self._publish_circuit_sensors(estimates)
        await self._check_sensors(now)
        await self._check_frost(now)
        return ids

    # ----------------------------------------------------------------- forecast
    async def _refresh_forecast(self, now: int) -> None:
        entity = self.options.weather_entity
        if not entity or now - self._forecast_at < FORECAST_REFRESH_S:
            return
        self._forecast_at = now
        try:
            resp = await self.ha.call_service("weather", "get_forecasts", {"type": "hourly"}, entity_id=entity, return_response=True)
        except HAError as err:
            _LOGGER.warning("Cannot read the forecast of %s: %s", entity, err)
            return
        rows = ((resp or {}).get(entity) or {}).get("forecast") or []
        self.forecast = sorted(
            (int(datetime.fromisoformat(r["datetime"]).timestamp()), float(r["temperature"]))
            for r in rows if r.get("datetime") and _float(r.get("temperature")) is not None
        )

    def _outdoor_at(self, start: int, end: int) -> float | None:
        """Mean forecast temperature over [start, end], or the nearest hour within 3 h."""
        if not self.forecast:
            return None
        inside = [t for ts, t in self.forecast if start - 1800 <= ts <= end]
        if inside:
            return round(sum(inside) / len(inside), 1)
        ts, t = min(self.forecast, key=lambda f: abs(f[0] - start))
        return t if abs(ts - start) <= 3 * 3600 else None

    def outdoor_now(self) -> float | None:
        return _float((self.states.get(self.options.outdoor_sensor) or {}).get("state")) if self.options.outdoor_sensor else None

    # ------------------------------------------------------------ notifications
    async def _notify(self, key: str, title: str, message: str, cooldown_s: float = 6 * 3600, now: float | None = None) -> bool:
        now = now if now is not None else time.time()
        if now - self._notified.get(key, -1e12) < cooldown_s:
            return False
        self._notified[key] = now
        service = self.options.notify_service
        try:
            if service:
                domain, _, name = service.partition(".")
                await self.ha.call_service(domain, name, {"title": title, "message": message})
            else:
                await self.ha.call_service("persistent_notification", "create",
                                           {"title": title, "message": message, "notification_id": f"rcp_{key}"})
        except HAError as err:
            _LOGGER.warning("Cannot notify %s: %s", key, err)
        self.audit.write(action="notify", client="controller", key=key, new=title, detail=message)
        return True

    def frost_alerts(self) -> dict[str, float]:
        """Heated rooms whose temperature is below ``frost_temp``. Only an alert: nothing is switched for it."""
        out = {}
        for link in self.topology.links.values():
            if link.room_id not in self.rooms or link.category == "none":
                continue
            temp = room_temperature(link, self.states)
            if temp is not None and temp < self.options.frost_temp:
                out[link.room_id] = temp
        return out

    async def _check_frost(self, now: int) -> None:
        cold = self.frost_alerts()
        for rid, temp in cold.items():
            name = self.rooms[rid].name
            await self._notify(f"frost_{rid}", f"{name}: sub antiîngheț",
                               f"{name} are {temp:.1f} °C, sub pragul de antiîngheț de {self.options.frost_temp:.1f} °C. "
                               "Centrala nu pornește pentru asta: setează Eco pe cameră dacă vrei să fie ținută caldă.",
                               cooldown_s=6 * 3600, now=now)

    async def _check_sensors(self, now: int) -> None:
        offline = sorted(
            self.rooms[l.room_id].name for l in self.topology.links.values()
            if l.room_id in self.rooms and l.category != "none" and l.circuit and l.temperature
            and (self.states.get(l.temperature) or {}).get("state") in (None, "unknown", "unavailable")
        )
        if offline:
            await self._notify("sensors_offline", "Senzori de cameră offline",
                               "Nu primesc temperatura de la: " + ", ".join(offline) + ". Aceste camere se încălzesc fără măsurare.",
                               cooldown_s=24 * 3600, now=now)

    # ------------------------------------------------------------------ control
    async def control_tick(self, estimates: dict, now: int) -> None:
        """Decide every circuit; send the decision for boilers in active mode."""
        now_dt = datetime.fromtimestamp(now, self.tz)
        opts = self.options
        outdoor = self.outdoor_now()
        by_circuit = {c["circuit"]: c["estimate"] for c in estimates["circuits"]}
        for boiler in self.topology.boilers:
            cfg = self.control.boiler(boiler.id)
            active = cfg["mode"] == "active"  # the add-on switches this boiler's circuits and valves
            thermostats = cfg["mode"] == "thermostats"  # the rooms' thermostats do; the add-on only sets them
            back_on = [a for a in cfg["takeover"] if (self.states.get(a) or {}).get("state") == "on"]
            if cfg["mode"] == "blocked":
                await self._blocked_tick(boiler, cfg, back_on, now, now_dt)
                continue
            for c in boiler.circuits:
                self._blocked_closed.discard(c)
                for l in self.topology.rooms_on_circuit(c):
                    self._blocked_off.discard(l.room_id)
            if (active or thermostats) and back_on:
                # The watchdog or someone else turned a taken-over automation back on: never fight it.
                self.control.set_boiler(boiler.id, "shadow")
                self.audit.write(room=boiler.id, action="control_mode", client="controller", old=cfg["mode"], new="shadow",
                                 takeover=cfg["takeover"], reason="automation_on", detail=", ".join(back_on))
                active = thermostats = False
            for circuit in boiler.circuits:
                st = self.states.get(circuit)
                attrs = (st or {}).get("attributes") or {}
                available = bool(st) and st.get("state") not in ("unavailable", "unknown")
                is_open = attrs.get("preset_mode") == OPEN_PRESET
                await self._check_switched(circuit, attrs.get("preset_mode"), active, now)
                links = self.topology.rooms_on_circuit(circuit)
                needs = [self._room_need(l, circuit, now, now_dt, is_open, outdoor) for l in links]
                est = by_circuit.get(circuit)
                pre_t = room_temperature(self.topology.link(est["room"]), self.states) if est else None
                d = decide_circuit(circuit, boiler.id, needs, est, now, is_open=is_open,
                                   hysteresis=opts.hysteresis, preheat_temp=pre_t)
                d = self._experiment(circuit, d, active, now)
                await self._track_preheat(circuit, d, est, pre_t, is_open, now)
                if d.open != is_open:
                    last = self.control.last_switch(circuit)
                    if last and now - last < opts.min_switch_minutes * 60 and d.reason != "frost":
                        d.held = True
                    elif active and available:
                        await self._command(circuit, "climate", "set_preset_mode",
                                            {"preset_mode": OPEN_PRESET if d.open else CLOSED_PRESET}, d, now)
                if active:
                    heat_rooms = {n.room for n in needs if n.heat}
                    if d.reason in ("preheat", "test_a") and d.detail:
                        heat_rooms.add(d.detail)
                    for l in links:
                        if not l.valve or l.valve not in self.states:
                            continue
                        want = l.room_id in heat_rooms
                        if (self.states[l.valve].get("state") == "on") != want:
                            await self._command(l.valve, "switch", "turn_on" if want else "turn_off", {}, d, now)
                self.decisions[circuit] = d
                self._track_heat_causes(needs, d, active or thermostats, now_dt)
        await self._heartbeat(now)

    async def _blocked_tick(self, boiler: Boiler, cfg: dict, back_on: list[str], now: int, now_dt: datetime) -> None:
        """Maintenance: keep every circuit (and valve) of the boiler closed. A circuit found open after it was
        closed was started from elsewhere (the boiler panel, HA): close it again, log it and notify."""
        for a in back_on:  # an automation turned back on would start the boiler again
            try:
                await self.ha.call_service("automation", "turn_off", {}, entity_id=a)
            except HAError as err:
                _LOGGER.warning("Cannot turn_off %s: %s", a, err)
        for circuit in boiler.circuits:
            st = self.states.get(circuit)
            attrs = (st or {}).get("attributes") or {}
            available = bool(st) and st.get("state") not in ("unavailable", "unknown")
            is_open = attrs.get("preset_mode") == OPEN_PRESET
            d = Decision(circuit, boiler.id, False, "blocked", cfg["message"])
            await self._check_switched(circuit, attrs.get("preset_mode"), True, now)
            if is_open and available:
                if circuit in self._blocked_closed:
                    self._blocked_closed.discard(circuit)
                    name = self._entity_names.get(circuit) or attrs.get("friendly_name") or circuit
                    self.audit.write(room=boiler.id, action="blocked_override", client="controller", entity=circuit)
                    await self._notify(f"blocked_{circuit}", f"{boiler.name}: pornită deși e blocată",
                                       f"{name} a fost pornit din afara add-on-ului (panoul centralei sau Home Assistant) "
                                       "cât timp centrala e blocată pentru mentenanță. L-am oprit din nou.",
                                       cooldown_s=1800, now=now)
                sent = self._pending_switch.get(circuit)
                if not (sent and sent[0] == CLOSED_PRESET and now - sent[1] < 120):  # give the last command time to land
                    await self._command(circuit, "climate", "set_preset_mode", {"preset_mode": CLOSED_PRESET}, d, now)
            elif not is_open and available:
                self._blocked_closed.add(circuit)
            for l in self.topology.rooms_on_circuit(circuit):
                if l.valve and (self.states.get(l.valve) or {}).get("state") == "on":
                    await self._command(l.valve, "switch", "turn_off", {}, d, now)
                await self._blocked_thermostat(boiler, l.room_id, now)
                cur = self.heat_causes.remove(l.room_id)
                if cur:
                    done = {k: cur.get(k) for k in ("cause", "summary", "name", "by", "since") if cur.get(k) is not None}
                    self.audit.write(room=l.room_id, action="heat_stop", client="controller", reason="blocked", **done)
            self._preheat.pop(circuit, None)
            self.decisions[circuit] = d

    async def _blocked_thermostat(self, boiler: Boiler, room_id: str, now: int) -> None:
        """Blocked boiler: the room's thermostat stays off, so it does not ask the boiler for heat. A thermostat
        found on after it was off was switched on from elsewhere (the device, HA): off again, logged, notified."""
        room = self.rooms.get(room_id)
        if room is None or not room.climate:
            return
        st = self.states.get(room.climate) or {}
        if st.get("state") in (None, "unavailable", "unknown"):
            return
        if st.get("state") == "off":
            self._blocked_off.add(room_id)
            return
        if "off" not in modes_of(st.get("attributes") or {}):
            return
        if room_id in self._blocked_off:
            self._blocked_off.discard(room_id)
            self.audit.write(room=room_id, action="blocked_thermostat_on", client="controller", entity=room.climate)
            await self._notify(f"blocked_thermo_{room_id}", f"{room.name}: termostat pornit deși centrala e blocată",
                               f"Termostatul din {room.name} a fost pornit cât timp {boiler.name} e blocată pentru "
                               "mentenanță. L-am oprit din nou.", cooldown_s=1800, now=now)
        try:
            await self.ha.call_service("climate", "set_hvac_mode", {"hvac_mode": "off"}, entity_id=room.climate)
            self.audit.write(room=room_id, action="heating_off", reason="blocked", client="controller")
        except HAError as err:
            _LOGGER.warning("Cannot switch %s off: %s", room.climate, err)

    def room_blocked(self, room_id: str) -> bool:
        link = self.topology.link(room_id)
        return bool(link and link.boiler and self.control.boiler(link.boiler)["mode"] == "blocked")

    async def _unblocked(self, boiler_id: str) -> None:
        """A boiler leaves maintenance: each room's thermostat goes back to what runs there now (its event's
        target, its manual heating) or to its Eco / after-event settings."""
        now = datetime.now(self.tz)
        for link in [l for l in self.topology.links.values() if l.boiler == boiler_id]:
            room = self.rooms.get(link.room_id)
            self._blocked_off.discard(link.room_id)
            if room is None or not room.climate:
                continue
            try:
                hold = self.holds.active(room.id)
                ev = self._event_running(room.id, now)
                if hold:
                    await self._apply_on(room, hold["target"])
                elif ev and not self.pause_for(room.id, now):
                    for key in [k for k in self._event_targets if k[0] == room.id]:
                        del self._event_targets[key]  # set again by the next event check
                else:
                    await self._restore(room, "unblocked")
            except HAError as err:
                _LOGGER.warning("Cannot restore %s after maintenance: %s", room.climate, err)
        await self._process_event_starts(now)

    def maintenance(self, room_id: str) -> dict | None:
        """The room's boiler is blocked for maintenance: its message (empty = the page's default text)."""
        link = self.topology.link(room_id)
        b = self.topology.boiler(link.boiler) if link and link.boiler else None
        if not b:
            return None
        cfg = self.control.boiler(b.id)
        return {"boiler": b.name, "message": cfg["message"]} if cfg["mode"] == "blocked" else None

    def _room_need(self, link, circuit: str, now: int, now_dt: datetime, is_open: bool, outdoor: float | None):
        """A room's need, with its coast time (from tau) and its setback floor before the next event."""
        opts = self.options
        temp = room_temperature(link, self.states)
        events = self.schedules.get(link.room_id, [])
        m = model_for(circuit, link.room_id, *self.models)
        coast = coast_minutes(temp, outdoor, m.tau_h, opts.coast_drop, opts.max_coast_minutes)
        floor = None
        nxt = next((e for e in events if not e["all_day"] and datetime.fromisoformat(e["start"]).timestamp() > now), None)
        if link.category == "event" and nxt is not None:
            start = datetime.fromisoformat(nxt["start"]).timestamp()
            if start - now <= opts.setback_horizon_hours * 3600:
                fc = self._outdoor_at(int(start) - int(opts.max_preheat_hours * 3600), int(start))
                floor = setback_floor(m, float(event_target(nxt, link)), fc if fc is not None else outdoor,
                                      MAINTAIN_MIN, opts.max_preheat_hours, opts.setback_temp)
        maintain = self.maintain_temp(link.room_id) if link.category != "none" else None
        return room_need(link, temp, events, now_dt, is_open=is_open, hysteresis=opts.hysteresis,
                         coast_min=coast, floor=floor, maintain=maintain, manual=self.manual_target(link.room_id),
                         paused=self.pause_for(link.room_id, now_dt) is not None)

    # -------------------------------------------------------------- who/what makes a room heat
    def _heat_cause(self, need, d: Decision, now: datetime) -> dict | None:
        """Why this room heats now: its event, manual heating (with who started it), Eco, preheat.
        A room that reached its target keeps its cause while the event or manual heating runs."""
        rid = need.room
        hold = self.holds.active(rid)
        if need.reason == "manual" or (need.reason == "warm" and hold and self._event_running(rid, now) is None):
            if hold:
                return {"cause": "planned" if hold["kind"] == "planned" else "manual", "by": hold.get("by"),
                        "name": hold.get("name"), "target": hold.get("target"), "key": hold["id"]}
            return {"cause": "manual", "target": need.target, "key": "manual"}
        if need.reason in ("event", "event_no_sensor", "warm", "coast"):
            ev = self._event_running(rid, now)
            if ev is not None:
                return {"cause": "event", "summary": ev["summary"], "target": need.target, "key": ev["start"]}
        if d.open and d.reason in ("preheat", "preheat_warm") and d.detail == rid:
            ev = next((e for e in self.schedules.get(rid, []) if not e["all_day"]
                       and datetime.fromisoformat(e["start"]) > now), None)
            return {"cause": "preheat", "summary": ev["summary"] if ev else None, "key": ev["start"] if ev else "preheat"}
        if need.heat and need.reason in ("maintain", "setback", "frost"):
            return {"cause": need.reason, "target": need.target, "key": need.reason}
        return None

    def _track_heat_causes(self, needs: list, d: Decision, active: bool, now: datetime) -> None:
        """Log when a room starts heating, for what (or whom), and when it stops. A stop counts only
        after HEAT_STOP_MINUTES without a cause, so the thermostat's on/off cycles are not logged
        (a "warm enough" pause counts at once; who paused it is in its own log line)."""
        for need in needs:
            rid = need.room
            if rid not in self.rooms:
                continue
            cause = self._heat_cause(need, d, now)
            cur = self.heat_causes.get(rid)
            if cause is not None:
                cause = {k: v for k, v in cause.items() if v is not None}
                if cur and cur.get("cause") == cause["cause"] and cur.get("key") == cause.get("key"):
                    if cur.get("idle_since"):
                        self.heat_causes.clear(rid, "idle_since")
                    continue
                entry = {**cause, "since": now.isoformat(), "shadow": not active}
                self.heat_causes.data[rid] = entry
                self.heat_causes.update(rid)
                self.audit.write(room=rid, action="heat_start", client="controller", prev=(cur or {}).get("cause"),
                                 **{k: v for k, v in entry.items() if k not in ("key", "since")})
                self.broadcast(rid, {"type": "room", "room": self.snapshot(rid)})
            elif cur:
                idle = cur.get("idle_since")
                if not idle and need.reason != "paused":  # "warm enough" stops it at once
                    self.heat_causes.update(rid, idle_since=now.isoformat())
                elif need.reason == "paused" or now - datetime.fromisoformat(idle) >= timedelta(minutes=HEAT_STOP_MINUTES):
                    self.heat_causes.remove(rid)
                    done = {k: cur.get(k) for k in ("cause", "summary", "name", "by", "since") if cur.get(k) is not None}
                    self.audit.write(room=rid, action="heat_stop", client="controller", reason=need.reason,
                                     shadow=not active, **done)
                    self.broadcast(rid, {"type": "room", "room": self.snapshot(rid)})

    # -------------------------------------------------------------- "warm enough": pausing a running event
    def event_now(self, room_id: str, now: datetime) -> dict | None:
        """The calendar event in progress in an event room (started, not just preheating)."""
        link = self.topology.link(room_id)
        if not link or link.category != "event":
            return None
        for ev in self.schedules.get(room_id, []):
            if not ev["all_day"] and datetime.fromisoformat(ev["start"]) <= now < datetime.fromisoformat(ev["end"]):
                return ev
        return None

    def pause_for(self, room_id: str, now: datetime) -> dict | None:
        """The pause of the event running now in the room, while it lasts."""
        p = self.pauses.get(room_id)
        if not p or now >= datetime.fromisoformat(p["until"]):
            return None
        ev = self.event_now(room_id, now)
        if ev is None or ev["start"] != p["event"]:
            return None
        return p

    async def _pause(self, room: Room, data: dict, client: str, now: datetime) -> None:
        ev = self.event_now(room.id, now)
        if ev is None:
            raise HoldError("no_event")
        end = datetime.fromisoformat(ev["end"])
        until = end
        if data.get("minutes") is not None:
            minutes = int(data["minutes"])
            if minutes < 5:
                raise HoldError("too_short")
            until = min(end, now + timedelta(minutes=minutes))
        target = self.event_target_for(room.id, ev)
        self.pauses.update(room.id, event=ev["start"], summary=ev["summary"], until=until.isoformat(), end=ev["end"],
                           target=target, resume_below=round(target - PAUSE_RESUME_DROP, 1),
                           by="admin" if client == "admin" else "guest", at=now.isoformat(),
                           name=actor_fields().get("name"))
        if self.holds.active(room.id):
            self.holds.remove(self.holds.active(room.id)["id"])
        self.audit.write(room=room.id, action="heating_paused", until=until.isoformat(), summary=ev["summary"], client=client)
        if room.climate:
            await self._restore(room, "paused")

    async def _resume(self, room: Room, reason: str, client: str, now: datetime) -> None:
        """End a pause; while its event still runs, the thermostat goes back to the event's target."""
        p = self.pauses.remove(room.id)
        if p is None:
            return
        self.audit.write(room=room.id, action="heating_resumed", reason=reason, summary=p.get("summary"), client=client)
        ev = self.event_now(room.id, now)
        if ev is None or ev["start"] != p["event"] or not room.climate:
            return
        target = self.event_target_for(room.id, ev)
        self._event_targets[(room.id, ev["start"], ev["summary"])] = target
        await self._apply_on(room, target, FINE_STEP)

    async def _process_pauses(self, now: datetime) -> None:
        """A pause ends with its event (the event's end restores the room), at its own end (1 h), or when the
        room has cooled PAUSE_RESUME_DROP °C under the event's target."""
        for room_id, p in list(self.pauses.data.items()):
            room = self.rooms.get(room_id)
            ev = self.event_now(room_id, now)
            if room is None or ev is None or ev["start"] != p.get("event"):
                self.pauses.remove(room_id)
                continue
            link = self.topology.link(room_id)
            temp = room_temperature(link, self.states) if link else None
            if now >= datetime.fromisoformat(p["until"]):
                await self._resume(room, "timer", "timer", now)
            elif temp is not None and temp <= p["resume_below"]:
                await self._resume(room, "cold", "timer", now)
            else:
                continue
            self.broadcast(room_id, {"type": "room", "room": self.snapshot(room_id)})

    def manual_target(self, room_id: str) -> float | None:
        """Target of the manual heating running in a room: what its thermostat shows (a guest preset may have
        changed it since), else the one it was started with."""
        hold = self.holds.active(room_id)
        if not hold:
            return None
        room = self.rooms.get(room_id)
        st = self.states.get(room.climate or "") or {} if room else {}
        target = (st.get("attributes") or {}).get("temperature")
        if st.get("state") not in (None, "off", "unavailable", "unknown") and isinstance(target, (int, float)):
            return float(target)
        return float(hold["target"])

    def maintain_temp(self, room_id: str) -> float | None:
        """Eco: the temperature kept in the room between events (Camere → Încălzire → Eco)."""
        value = (self.room_settings.get(room_id) or {}).get("maintain_temp")
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    def set_maintain_temp(self, room_id: str, value: float | None, client: str = "admin") -> float | None:
        if room_id not in self.rooms:
            raise KeyError(room_id)
        old = self.maintain_temp(room_id)
        if value is None:
            self.room_settings.clear(room_id, "maintain_temp")
        else:
            value = round(float(value), 1)
            if not MAINTAIN_MIN <= value <= MAINTAIN_MAX:
                raise ValueError("bad maintain temperature")
            self.room_settings.update(room_id, maintain_temp=value)
        self.audit.write(room=room_id, action="maintain_temp", client=client, old=old, new=value)
        return value

    def _experiment(self, circuit: str, d: Decision, active: bool, now: int) -> Decision:
        """A scheduled test overrides the decision (frost protection excepted)."""
        exp = self.control.experiment(circuit)
        if not exp or now < exp["start"]:
            return d
        if not active:
            self.control.finish_experiment(circuit, exp, "aborted: boiler not active")
            return d
        if d.reason in ("preheat", "event", "event_no_sensor", "manual", "setback", "maintain", "coast"):
            self.control.finish_experiment(circuit, exp, f"aborted: {d.reason.replace('_', ' ')}")
            asyncio.create_task(self._notify(f"test_{circuit}", "Test de încălzire oprit",
                                             f"Testul pe {circuit} s-a oprit: circuitul e necesar ({REASON_RO.get(d.reason, d.reason)})."))
            return d
        temp = room_temperature(self.topology.link(exp["room"]), self.states)
        exp, want = experiment_step(exp, temp, now)
        if exp.get("phase") == "done":
            self.control.finish_experiment(circuit, exp, "done")
            return d
        self.control.set_experiment(circuit, exp)
        if want is None or d.reason == "frost":
            return d
        return Decision(circuit, d.boiler, want, "test_a" if exp["phase"] == "A" else "test_b", exp["room"], d.rooms)

    async def _track_preheat(self, circuit: str, d: Decision, est: dict | None, temp: float | None, is_open: bool, now: int) -> None:
        """While preheating, project when the room reaches its target; warn once if it will be late."""
        if d.reason not in ("preheat", "preheat_warm") or not est:
            self._preheat.pop(circuit, None)
            return
        plan = self._preheat.get(circuit)
        if plan is None or plan["event_start"] != est["event_start"]:
            if not is_open:
                return
            plan = self._preheat[circuit] = {"event_start": est["event_start"], "opened": now, "t0": temp,
                                             "rate": est["rate"], "dead_min": est["dead_min"], "target": est["target"],
                                             "room": est["room"], "warned": False}
        if temp is None:
            d.progress = {"status": "no_sensor"}
            return
        elapsed = (now - plan["opened"]) / 60
        rate = plan["rate"]
        if elapsed > plan["dead_min"] + 20 and plan["t0"] is not None and temp > plan["t0"]:
            rate = min(rate, (temp - plan["t0"]) / ((elapsed - plan["dead_min"]) / 60))  # what the room really does
        rest = max(0.0, plan["dead_min"] - elapsed) + max(0.0, plan["target"] - temp) / max(rate, 0.1) * 60
        arrival = int(now + rest * 60)
        late = arrival > plan["event_start"] + self.options.late_margin_minutes * 60
        d.progress = {"status": "late" if late else "on_track", "arrival": arrival, "rate": round(rate, 2),
                      "room": plan["room"], "event_start": plan["event_start"], "target": plan["target"]}
        if late and not plan["warned"]:
            plan["warned"] = True
            name = self.rooms[plan["room"]].name if plan["room"] in self.rooms else plan["room"]
            when = datetime.fromtimestamp(arrival, self.tz).strftime("%H:%M")
            await self._notify(f"late_{circuit}_{plan['event_start']}", "Preîncălzirea întârzie",
                               f"{name} ajunge la {plan['target']} °C pe la {when}, după începutul evenimentului "
                               f"({datetime.fromtimestamp(plan['event_start'], self.tz).strftime('%H:%M')}).")

    async def _check_switched(self, circuit: str, preset: str | None, active: bool, now: int) -> None:
        sent = self._pending_switch.get(circuit)
        if not sent:
            return
        if preset == sent[0]:
            self._pending_switch.pop(circuit, None)
        elif active and now - sent[1] >= SWITCH_CONFIRM_S:
            self._pending_switch.pop(circuit, None)
            await self._notify(f"switch_{circuit}", "Circuitul nu a comutat",
                               f"{circuit} a primit {sent[0]} acum {round((now - sent[1]) / 60)} min, dar raportează {preset}.")

    async def _publish_circuit_sensors(self, estimates: dict) -> None:
        by_circuit = {c["circuit"]: c for c in estimates["circuits"]}
        for boiler in self.topology.boilers:
            mode = self.control.boiler(boiler.id)["mode"]
            for circuit in boiler.circuits:
                obj = circuit.split(".", 1)[1]
                e = (by_circuit.get(circuit) or {}).get("estimate")
                d = self.decisions.get(circuit)
                rows = [
                    (f"sensor.heating_{obj}_next_start", e and datetime.fromtimestamp(e["start"], self.tz).isoformat(),
                     {"device_class": "timestamp", "friendly_name": f"{boiler.name} următoarea pornire a încălzirii", "icon": "mdi:radiator",
                      "circuit": circuit, "room": e and e["room"], "event_summary": e and e["event_summary"],
                      "event_start": e and datetime.fromtimestamp(e["event_start"], self.tz).isoformat(),
                      "lead_minutes": e and e["lead_min"], "confidence": e and e["confidence"]}),
                    (f"sensor.heating_{obj}_decision", d and ("open" if d.open else "closed"),
                     {"friendly_name": f"{boiler.name} decizie încălzire", "icon": "mdi:valve", "circuit": circuit, "mode": mode,
                      "reason": d and d.reason, "detail": d and d.detail, "held": d and d.held,
                      "late": bool(d and d.progress and d.progress.get("status") == "late")}),
                ]
                for entity_id, state, attrs in rows:
                    state = state or "unknown"
                    key = (state, tuple(sorted((k, str(v)) for k, v in attrs.items())))
                    if self._published.get(entity_id) == key:
                        continue
                    try:
                        await self.ha.set_state(entity_id, state, attrs)
                        self._published[entity_id] = key
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.warning("Cannot publish %s: %s", entity_id, err)

    def schedule_experiment(self, circuit: str, data: dict, client: str = "admin") -> dict:
        boiler = self.topology.boiler_of_circuit(circuit)
        if boiler is None:
            raise KeyError(circuit)
        if self.control.boiler(boiler.id)["mode"] != "active":
            raise ValueError("Pune întâi centrala pe Activ: testul comută circuitul")
        room = data.get("room") or next((l.room_id for l in self.topology.rooms_on_circuit(circuit) if l.temperature), None)
        if not room or not (self.topology.link(room) and self.topology.link(room).temperature):
            raise ValueError("Testul are nevoie de o cameră cu senzor de temperatură pe acest circuit")
        try:
            exp = {"start": int(data["start"]), "rise": float(data.get("rise", 3)), "max_hours": float(data.get("max_hours", 4)),
                   "cool_hours": float(data.get("cool_hours", 8)), "room": room, "phase": "wait"}
        except (KeyError, TypeError, ValueError):
            raise ValueError("Începutul, creșterea și duratele trebuie să fie numere")
        if not (0.5 <= exp["rise"] <= 10 and 0.5 <= exp["max_hours"] <= 12 and 0 <= exp["cool_hours"] <= 24):
            raise ValueError("Creștere 0,5–10 °C, încălzire 0,5–12 h, răcire 0–24 h")
        end = exp["start"] + (exp["max_hours"] + exp["cool_hours"]) * 3600
        for l in self.topology.rooms_on_circuit(circuit):
            for ev in self.schedules.get(l.room_id, []):
                if not ev["all_day"] and datetime.fromisoformat(ev["start"]).timestamp() - self.fixed_lead_minutes(self.rooms[l.room_id]) * 60 < end \
                        and datetime.fromisoformat(ev["end"]).timestamp() > exp["start"]:
                    raise ValueError(f"{self.rooms[l.room_id].name} are „{ev['summary']}” în timpul testului")
        self.control.set_experiment(circuit, exp)
        self.audit.write(action="test_scheduled", client=client, entity=circuit, new=exp["start"], room=room)
        return exp

    def cancel_experiment(self, circuit: str, client: str = "admin") -> None:
        exp = self.control.experiment(circuit)
        if exp:
            self.control.finish_experiment(circuit, exp, "cancelled")
            self.audit.write(action="test_cancelled", client=client, entity=circuit)

    async def _command(self, entity_id: str, domain: str, service: str, data: dict, d: Decision, now: int) -> None:
        try:
            await self.ha.call_service(domain, service, data, entity_id=entity_id)
        except HAError as err:
            _LOGGER.warning("Cannot %s.%s %s: %s", domain, service, entity_id, err)
            self.audit.write(action="control_error", client="controller", entity=entity_id, new=service, error=str(err))
            return
        if domain == "climate":
            self.control.switched(entity_id, now)
            self._pending_switch[entity_id] = (data.get("preset_mode"), now)
        self.audit.write(action="control", client="controller", entity=entity_id, new=data.get("preset_mode") or service,
                         reason=d.reason, detail=d.detail)

    async def _heartbeat(self, now: int) -> None:
        active = [b.id for b in self.topology.boilers if self.control.boiler(b.id)["mode"] == "active"]
        thermo = [b.id for b in self.topology.boilers if self.control.boiler(b.id)["mode"] == "thermostats"]
        try:
            await self.ha.set_state(
                HEARTBEAT_ENTITY,
                datetime.fromtimestamp(now, self.tz).isoformat(),
                {"device_class": "timestamp", "friendly_name": "Semnal de funcționare controler încălzire", "icon": "mdi:heart-pulse",
                 "active_boilers": active,
                 "thermostat_boilers": thermo,
                 "blocked_boilers": [b.id for b in self.topology.boilers if self.control.boiler(b.id)["mode"] == "blocked"],
                 "takeover_automations": sorted({a for b in self.topology.boilers for a in self.control.boiler(b.id)["takeover"]
                                                 if self.control.boiler(b.id)["mode"] in COMMANDING})},
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Cannot publish %s: %s", HEARTBEAT_ENTITY, err)

    async def set_boiler_control(self, boiler_id: str, mode: str | None, takeover: list[str] | None, client: str = "admin",
                                 message: str | None = None) -> dict:
        """Change a boiler's mode, takeover automations or maintenance message. Active and blocked turn the
        takeover automations off, shadow back on."""
        if not self.topology.boiler(boiler_id):
            raise KeyError(boiler_id)
        before = self.control.boiler(boiler_id)
        after = self.control.set_boiler(boiler_id, mode, takeover, message)
        was, now_cmd = before["mode"] in COMMANDING, after["mode"] in COMMANDING
        if now_cmd != was or (now_cmd and after["takeover"] != before["takeover"]):
            if now_cmd:
                off = after["takeover"]
                on = [a for a in before["takeover"] if a not in after["takeover"]] if was else []
            else:
                off, on = [], before["takeover"] if was else []
            for service, autos in (("turn_off", off), ("turn_on", on)):
                for a in autos:
                    try:
                        await self.ha.call_service("automation", service, {}, entity_id=a)
                    except HAError as err:
                        _LOGGER.warning("Cannot %s %s: %s", service, a, err)
        if after["mode"] != before["mode"] or after["takeover"] != before["takeover"]:
            self.audit.write(room=boiler_id, action="control_mode", client=client, old=before["mode"], new=after["mode"],
                             takeover=after["takeover"])
        if after["message"] != before["message"]:
            self.audit.write(room=boiler_id, action="maintenance_message", client=client, old=before["message"], new=after["message"])
        if before["mode"] == "blocked" and after["mode"] != "blocked":
            await self._unblocked(boiler_id)
        if after["mode"] != before["mode"] or after["message"] != before["message"]:
            for link in self.topology.links.values():
                if link.boiler == boiler_id and link.room_id in self.rooms:
                    self.broadcast(link.room_id, {"type": "room", "room": self.snapshot(link.room_id)})
        return after

    def control_view(self) -> dict:
        boilers = []
        for b in self.topology.boilers:
            cfg = self.control.boiler(b.id)
            circuits = []
            for c in b.circuits:
                attrs = (self.states.get(c) or {}).get("attributes") or {}
                d = self.decisions.get(c)
                circuits.append({"entity_id": c, "name": self._entity_names.get(c) or attrs.get("friendly_name") or c,
                                 "preset_mode": attrs.get("preset_mode"), "last_switch": self.control.last_switch(c),
                                 "decision": d.as_dict() if d else None, "experiment": self.control.experiment(c),
                                 "rooms": [{"room": l.room_id, "name": self.rooms[l.room_id].name if l.room_id in self.rooms else l.room_id,
                                            "sensor": l.temperature} for l in self.topology.rooms_on_circuit(c)]})
            boilers.append({"id": b.id, "name": b.name, **cfg, "circuits": circuits})
        automations = sorted(
            ({"entity_id": e, "name": (st.get("attributes") or {}).get("friendly_name") or e, "state": st.get("state")}
             for e, st in self.states.items() if e.startswith("automation.")),
            key=lambda a: a["name"].lower(),
        )
        o = self.options
        return {"boilers": boilers, "automations": automations, "heartbeat": HEARTBEAT_ENTITY,
                "experiment_log": list(reversed(self.control.data.get("experiment_log", [])[-20:])),
                "settings": {"frost_temp": o.frost_temp, "hysteresis_minus": o.hysteresis_minus, "hysteresis_plus": o.hysteresis_plus, "min_switch_minutes": o.min_switch_minutes,
                             "coast_drop": o.coast_drop, "max_coast_minutes": o.max_coast_minutes,
                             "max_preheat_hours": o.max_preheat_hours, "setback_horizon_hours": o.setback_horizon_hours}}

    def _save_estimates(self, data: dict, now: int) -> None:
        for c in data["circuits"]:
            e = c["estimate"]
            if not e:
                continue
            self.datalog.save_estimate(
                {
                    "circuit": c["circuit"], "event_start": e["event_start"], "room": e["room"], "event_end": e["event_end"],
                    "event_summary": e["event_summary"], "target": e["target"], "est_start": e["start"],
                    "lead_min": e["lead_min"], "fixed_lead_min": e["fixed_lead_min"], "computed_at": now,
                    "confidence": e["confidence"], "runs": e["runs"], "n_open": e["n_open"], "rate": e["rate"],
                    "dead_min": e["dead_min"], "t_now": e["t_now"], "t_at_start": e["t_at_start"], "outdoor": e["outdoor"],
                }
            )
        self.datalog.evaluate_estimates(now)

    def estimates(self, now: int | None = None) -> dict:
        """Shadow estimates: when each circuit should open for its rooms' next events. Nothing is switched."""
        now = int(now if now is not None else time.time())
        outdoor = self.outdoor_now()
        plans, unlinked = [], []
        for room_id, link in self.topology.links.items():
            room = self.rooms.get(room_id)
            if room is None or link.category != "event":
                continue
            ev = next(
                (e for e in self.schedules.get(room_id, []) if not e["all_day"] and datetime.fromisoformat(e["start"]).timestamp() > now),
                None,
            )
            if ev is None:
                continue
            if not link.circuit:
                unlinked.append({"room": room_id, "name": room.name, "event_summary": ev["summary"],
                                 "event_start": int(datetime.fromisoformat(ev["start"]).timestamp())})
                continue
            t_now = room_temperature(link, self.states)
            target = ev["target"] if ev.get("target_set") or link.comfort is None else link.comfort
            cand = Candidate(
                room=room_id,
                event_summary=ev["summary"],
                event_start=int(datetime.fromisoformat(ev["start"]).timestamp()),
                event_end=int(datetime.fromisoformat(ev["end"]).timestamp()),
                target=float(target),
                t_now=t_now if t_now is not None else (self.maintain_temp(room_id) or self.options.setback_temp),
                floor=self.maintain_temp(room_id),
                fixed_lead_min=self.fixed_lead_minutes(room),
                assumed_temp=t_now is None,
            )
            plan = next((p for p in plans if p.circuit == link.circuit), None)
            if plan is None:
                boiler = self.topology.boiler_of_circuit(link.circuit)
                plan = CircuitPlan(link.circuit, boiler.id if boiler else None)
                plans.append(plan)
            plan.candidates.append(cand)
        circuits = plan_circuits(plans, self.models, outdoor, now, self._outdoor_at if self.forecast else None)
        self.room_leads = {e["room"]: int(e["lead_min"]) for c in circuits for e in c["rooms"]}
        names = {r: self.rooms[r].name for r in self.rooms}
        for c in circuits:
            b = self.topology.boiler(c["boiler"])
            attrs = (self.states.get(c["circuit"]) or {}).get("attributes") or {}
            c["boiler_name"] = b.name if b else c["boiler"]
            c["zone"] = attrs.get("zone_number")
            c["name"] = self._entity_names.get(c["circuit"]) or attrs.get("friendly_name") or c["circuit"]
            c["open_now"] = is_circuit_open(self.states.get(c["circuit"]))
            if c["estimate"]:
                c["estimate"]["room_name"] = names.get(c["estimate"]["room"], c["estimate"]["room"])
        circuits.sort(key=lambda c: c["estimate"]["start"] if c["estimate"] else 0)
        for c in circuits:
            for e in c["rooms"]:
                e["room_name"] = names.get(e["room"], e["room"])
        return {"now": now, "outdoor": outdoor, "forecast": bool(self.forecast), "lead_mode": self.lead_mode(),
                "circuits": circuits, "unlinked": sorted(unlinked, key=lambda u: u["event_start"])}

    def update_link(self, room_id: str, values: dict, client: str = "admin"):
        link = self.topology.update_room(room_id, values)
        self._index_plant()
        self.audit.write(room=room_id, action="plant_link", client=client, **{k: values[k] for k in values})
        return link

    def plant(self) -> dict:
        """Boilers with live circuit state, and every room's link, for the admin page."""
        boilers = []
        for b in self.topology.boilers:
            circuits = []
            for c in b.circuits:
                st = self.states.get(c) or {}
                attrs = st.get("attributes") or {}
                circuits.append(
                    {
                        "entity_id": c,
                        "name": self._entity_names.get(c) or attrs.get("friendly_name") or c,
                        "zone": attrs.get("zone_number"),
                        "available": bool(st) and st.get("state") not in ("unavailable", "unknown"),
                        "open": is_circuit_open(st),
                        "preset_mode": attrs.get("preset_mode"),
                        "heat_request": _float(attrs.get("heat_request")),
                        "target": _float(attrs.get("temperature")),
                        "rooms": [l.room_id for l in self.topology.rooms_on_circuit(c)],
                    }
                )
            boilers.append({"id": b.id, "name": b.name, "circuits": circuits, "open": sum(c["open"] for c in circuits),
                            "floors": b.floors, "rooms": b.rooms})
        rooms, cold = [], self.frost_alerts()
        for rid, room in self.rooms.items():
            link = self.topology.link(rid)
            if link is None:
                continue
            rooms.append(
                {
                    **link.as_dict(),
                    "name": room.name,
                    "subtitle": room.subtitle,
                    "temp_now": room_temperature(link, self.states),
                    "below_frost": rid in cold,
                    "valve_open": is_valve_open(self.states.get(link.valve)) if link.valve else None,
                    # Thermostats mode: the circuit is always on, the room's thermostat says whether it heats.
                    "thermostat_heating": self.thermostat_heats(rid) if self.thermostat_mode(rid) else None,
                    "issues": self.topology.issues(rid, self.states),
                }
            )
        exclude = self._sensor_exclude
        circuits = set(self.topology.circuits)
        sensors = {
            e: _float(st.get("state")) for e, st in self.states.items()
            if e.startswith("sensor.") and e not in exclude and (st.get("attributes") or {}).get("device_class") == "temperature"
        }
        # A room thermostat's own reading can be the room temperature too (not the boilers' circuits).
        sensors.update({
            e: _float((st.get("attributes") or {}).get("current_temperature")) for e, st in self.states.items()
            if e.startswith("climate.") and e not in circuits and e not in exclude
            and (st.get("attributes") or {}).get("current_temperature") not in (None, 0, 0.0)
        })
        candidates = {
            "valves": sorted(e for e in self.states if e.startswith("switch.")),
            "sensors": sorted(sensors),
            "sensor_values": sensors,
        }
        return {"boilers": boilers, "rooms": rooms, "candidates": candidates, "floors": self.floors,
                "default_target": self.options.default_target_temp, "frost_temp": self.options.frost_temp}

    def update_boiler_floors(self, boiler_id: str, floors: list[str], client: str = "admin"):
        before = list((self.topology.boiler(boiler_id) or Boiler("", "")).floors)
        b = self.topology.update_boiler(boiler_id, floors=floors)
        self._index_plant()
        self.audit.write(room=boiler_id, action="boiler_floors", client=client, old=before, new=b.floors)
        return b

    # ---------------------------------------------------------------- schedules
    async def schedule_loop(self) -> None:
        while True:
            await asyncio.sleep(SCHEDULE_REFRESH_S)
            if self.ha.connected.is_set():
                try:
                    await self.refresh_all_schedules()
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Schedule refresh failed")

    async def refresh_all_schedules(self) -> None:
        await asyncio.gather(*(self.refresh_schedule(r) for r in list(self.rooms)), return_exceptions=True)

    def lead_source(self, room: Room) -> str:
        """Where the room's lead time comes from: "estimated", "room" (set for this room) or "all"."""
        if self.lead_mode() == "estimated" and room.id in self.room_leads:
            return "estimated"
        return "room" if isinstance((self.room_settings.get(room.id) or {}).get("lead_minutes"), int) else "all"

    def lead_mode(self) -> str:
        """"estimated": preconditioning uses the learned lead of each room's next event; "fixed": the set lead time."""
        return (self.room_settings.get(ALL_ROOMS) or {}).get("lead_mode") or "fixed"

    async def set_lead_mode(self, mode: str, client: str = "admin") -> str:
        if mode not in ("fixed", "estimated"):
            raise ValueError("bad lead mode")
        old = self.lead_mode()
        self.room_settings.update(ALL_ROOMS, lead_mode=mode)
        self.audit.write(room="all", action="lead_mode", client=client, old=old, new=mode)
        await self._apply_leads(force=True)
        return mode

    async def _apply_leads(self, force: bool = False) -> None:
        """Recompute every event's precondition start from the current lead (fixed or estimated)."""
        if self.lead_mode() != "estimated" and not force:
            return
        for rid, events in self.schedules.items():
            room = self.rooms.get(rid)
            if room is None:
                continue
            lead = self.lead_minutes(room)
            changed = False
            for ev in events:
                if ev["all_day"]:
                    continue
                pre = (datetime.fromisoformat(ev["start"]) - timedelta(minutes=lead)).isoformat()
                if ev["precondition_start"] != pre:
                    ev["precondition_start"], ev["lead_minutes"], changed = pre, lead, True
            if changed:
                await self._publish_precondition_sensor(room)
                self.broadcast(rid, {"type": "room", "room": self.snapshot(rid)})

    def default_lead_minutes(self) -> int:
        saved = (self.room_settings.get(ALL_ROOMS) or {}).get("lead_minutes")
        return saved if isinstance(saved, int) else DEFAULT_LEAD_MINUTES

    def lead_minutes(self, room: Room) -> int:
        """The lead used for preconditioning: the estimated one when the lead mode is "estimated" and the
        room has an estimate, else the fixed one."""
        if self.lead_mode() == "estimated" and room.id in self.room_leads:
            return self.room_leads[room.id]
        return self.fixed_lead_minutes(room)

    def fixed_lead_minutes(self, room: Room) -> int:
        """Pre-heat/pre-cool lead before each event, set on the admin page. Calendar events never
        carry one: the room's own value wins, else the value for all rooms (120 min out of the box)."""
        saved = (self.room_settings.get(room.id) or {}).get("lead_minutes")
        return saved if isinstance(saved, int) else self.default_lead_minutes()

    @staticmethod
    def _check_lead(minutes) -> None:
        if not isinstance(minutes, int) or isinstance(minutes, bool) or not 0 <= minutes <= MAX_LEAD_MINUTES:
            raise ValueError("bad lead time")

    async def set_lead_minutes_all(self, minutes: int | None, client: str = "admin") -> int:
        """Admin page: one lead time for every room (replaces each room's own); None = 120 min."""
        if minutes is None:
            self.room_settings.clear(ALL_ROOMS, "lead_minutes")
        else:
            self._check_lead(minutes)
            self.room_settings.update(ALL_ROOMS, lead_minutes=minutes)
        for rid in list(self.room_settings.data):
            if rid != ALL_ROOMS and "lead_minutes" in (self.room_settings.get(rid) or {}):
                self.room_settings.clear(rid, "lead_minutes")
        new = self.default_lead_minutes()
        self.audit.write(room="all", action="lead_time", new=new, source="all", client=client)
        await self.refresh_all_schedules()
        return new

    # ------------------------------------------------------------ print caption
    def default_print_caption(self) -> str:
        saved = (self.room_settings.get(ALL_ROOMS) or {}).get("print_caption")
        return saved if isinstance(saved, str) else DEFAULT_PRINT_CAPTION

    def print_caption(self, room_id: str) -> str:
        """Text printed under the room's QR code: the room's own, else the one for all rooms."""
        saved = (self.room_settings.get(room_id) or {}).get("print_caption")
        return saved if isinstance(saved, str) else self.default_print_caption()

    def has_own_caption(self, room_id: str) -> bool:
        return isinstance((self.room_settings.get(room_id) or {}).get("print_caption"), str)

    @staticmethod
    def _clean_caption(text) -> str:
        if not isinstance(text, str):
            raise ValueError("bad caption")
        text = " ".join(text.split())
        if len(text) > MAX_CAPTION_LEN:
            raise ValueError("caption too long")
        return text

    def set_print_caption(self, room_id: str, text: str | None) -> str:
        """Admin page: the room's print caption; None goes back to the text for all rooms."""
        if text is None:
            self.room_settings.clear(room_id, "print_caption")
        else:
            self.room_settings.update(room_id, print_caption=self._clean_caption(text))
        new = self.print_caption(room_id)
        self.audit.write(room=room_id, action="print_caption", new=new, client="admin")
        return new

    def set_print_caption_all(self, text: str | None) -> str:
        """Admin page: the caption for every room (replaces each room's own text); None = built-in default."""
        if text is None:
            self.room_settings.clear(ALL_ROOMS, "print_caption")
        else:
            self.room_settings.update(ALL_ROOMS, print_caption=self._clean_caption(text))
        for rid in list(self.room_settings.data):
            if rid != ALL_ROOMS and self.has_own_caption(rid):
                self.room_settings.clear(rid, "print_caption")
        new = self.default_print_caption()
        self.audit.write(room="all", action="print_caption", new=new, client="admin")
        return new

    async def set_lead_minutes(self, room_id: str, minutes: int | None, client: str = "admin") -> int:
        """Admin page: the room's lead time in minutes, or None to go back to the value for all rooms."""
        room = self.rooms[room_id]
        old = self.lead_minutes(room)
        if minutes is None:
            self.room_settings.clear(room_id, "lead_minutes")
        else:
            self._check_lead(minutes)
            self.room_settings.update(room_id, lead_minutes=minutes)
        new = self.lead_minutes(room)
        self.audit.write(room=room_id, action="lead_time", old=old, new=new, source=self.lead_source(room), client=client)
        await self.refresh_schedule(room_id)
        return new

    async def refresh_schedule(self, room_id: str) -> None:
        room = self.rooms.get(room_id)
        if room is None:
            return
        async with self._schedule_locks[room_id]:
            now = datetime.now(self.tz)
            raw: list[dict] = []
            # A calendar that can't be read right now (unavailable while its integration reloads, or a failed
            # call) keeps the room's last schedule: an empty one would end preheats and close circuits.
            known = room_id in self._calendar_events
            if room.calendar:
                state = (self.states.get(room.calendar) or {}).get("state")
                if known and state in UNREADABLE:
                    return
                end = now + timedelta(days=self.options.schedule_days)
                try:
                    resp = await self.ha.call_service(
                        "calendar",
                        "get_events",
                        {"start_date_time": now.isoformat(), "end_date_time": end.isoformat()},
                        entity_id=room.calendar,
                        return_response=True,
                    )
                except HAError as err:
                    _LOGGER.warning("Cannot read %s: %s%s", room.calendar, err, "; keeping its last schedule" if known else "")
                    if known:
                        return
                    resp = None
                answer = (resp or {}).get(room.calendar)
                if answer is None and known:
                    _LOGGER.warning("No answer from %s; keeping its last schedule", room.calendar)
                    return
                raw = (answer or {}).get("events") or []
            self._calendar_events[room_id] = build_events(
                raw,
                lead_minutes=self.lead_minutes(room),
                default_target=self.options.default_target_temp,
                tz=self.tz,
                now=now,
            )
            changed = self.compose_schedules()
        await self._publish_precondition_sensor(room)
        self.broadcast(room_id, {"type": "room", "room": self.snapshot(room_id)})
        for rid in changed - {room_id}:
            self.broadcast(rid, {"type": "room", "room": self.snapshot(rid)})

    # ------------------------------------------------------------ linked heating (linked.py)
    def compose_schedules(self) -> set[str]:
        """Each room's events = its calendar's + the events linked to it from other rooms. Returns the rooms
        whose events changed."""
        names = {rid: r.name for rid, r in self.rooms.items()}
        linked = derive_linked(self._calendar_events, self.linked, names,
                               lambda rid: self.lead_minutes(self.rooms[rid]), self.options.default_target_temp)
        changed = set()
        for rid in set(self._calendar_events) | set(linked) | {r for r in self.schedules if r in self.rooms}:
            events = sorted(self._calendar_events.get(rid, []) + linked.get(rid, []), key=lambda e: e["start"])
            if events != self.schedules.get(rid):
                changed.add(rid)
                self.schedules[rid] = events
        return changed

    def linked_view(self, room_id: str) -> dict:
        """Admin page: this room's rule, its upcoming matching events with their rooms, and the rooms to choose from."""
        rule = self.linked.rule(room_id) or {"match": "", "rooms": []}
        events = []
        for ev in self._calendar_events.get(room_id, []):
            if linked_matches(ev, rule["match"]):
                events.append({"start": ev["start"], "end": ev["end"], "summary": ev["summary"], "owner": ev.get("owner") or "",
                               "rooms": self.linked.rooms_for(room_id, ev), "custom": self.linked.is_custom(room_id, ev)})
        return {"match": rule["match"], "rooms": rule["rooms"], "events": events[:8]}

    def linked_candidates(self) -> list[dict]:
        """Rooms that can be heated for a linked event: heated after events, with a circuit."""
        out = []
        for rid, room in sorted(self.rooms.items(), key=lambda x: (x[1].subtitle, x[1].name)):
            link = self.topology.link(rid)
            out.append({"id": rid, "name": room.name, "floor": room.subtitle,
                        "ok": bool(link and link.category == "event" and link.circuit),
                        "why": "" if link and link.category == "event" and link.circuit else
                        ("fără circuit" if not (link and link.circuit) else "nu e pe „După evenimentele din calendar”")})
        return out

    def set_linked_rule(self, room_id: str, match: str, rooms: list[str], client: str = "admin") -> dict:
        rooms = [r for r in rooms if r in self.rooms]
        before = self.linked.rule(room_id)
        rule = self.linked.set_rule(room_id, match, rooms)
        self.audit.write(room=room_id, action="linked_rule", client=client, old=before, new=rule)
        self._linked_changed()
        return self.linked_view(room_id)

    def set_linked_event(self, room_id: str, start: str, rooms: list[str] | None, client: str = "admin") -> dict:
        if not any(e["start"] == start for e in self._calendar_events.get(room_id, [])):
            raise KeyError(start)
        rooms = None if rooms is None else [r for r in rooms if r in self.rooms]
        self.linked.set_event(room_id, start, rooms)
        self.audit.write(room=room_id, action="linked_event", client=client, start=start, new=rooms)
        self._linked_changed()
        return self.linked_view(room_id)

    def _linked_changed(self) -> None:
        self.linked.prune(datetime.now(self.tz))
        for rid in self.compose_schedules():
            self.broadcast(rid, {"type": "room", "room": self.snapshot(rid)})

    async def _publish_precondition_sensor(self, room: Room) -> None:
        if not self.options.publish_precondition_sensors:
            return
        ev = next_precondition(self.schedules.get(room.id, []), datetime.now(self.tz))
        entity_id = f"sensor.{room.id}_next_precondition"
        state = ev["precondition_start"] if ev else "unknown"
        attrs = {
            "device_class": "timestamp",
            "friendly_name": f"{room.name} următoarea preîncălzire",
            "icon": "mdi:thermometer-auto",
            "room": room.id,
            "climate_entity": room.climate,
            "event_summary": ev["summary"] if ev else None,
            "event_start": ev["start"] if ev else None,
            "event_end": ev["end"] if ev else None,
            "target_temperature": ev["target"] if ev else None,
            "lead_minutes": ev["lead_minutes"] if ev else None,
        }
        key = (state, tuple(sorted((k, str(v)) for k, v in attrs.items())))
        if self._published.get(entity_id) == key:
            return
        try:
            await self.ha.set_state(entity_id, state, attrs)
            self._published[entity_id] = key
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Cannot publish %s: %s", entity_id, err)

    # ----------------------------------------------------------------- snapshot
    def snapshot(self, room_id: str) -> dict:
        room = self.rooms[room_id]
        cl = self.states.get(room.climate or "") or {}
        attrs = cl.get("attributes") or {}

        def num(v):
            return float(v) if isinstance(v, (int, float)) else None

        hum = self.states.get(room.humidity or "") if room.humidity else None
        out = self.states.get(self.options.outdoor_sensor) if self.options.outdoor_sensor else None

        def state_num(st):
            try:
                return float(st["state"]) if st else None
            except (TypeError, ValueError):
                return None

        # The sensor the heating decides on (Instalație), as on the admin page; else the thermostat's reading.
        link = self.topology.link(room.id)
        current = room_temperature(link, self.states) if link else None
        if current is None:
            current = num(attrs.get("current_temperature"))
        if current is None and room.temperature:
            current = state_num(self.states.get(room.temperature))
        heating_on, action_known = self._heating_on(room, cl, current)
        lo = max(room.min_temp, num(attrs.get("min_temp")) or room.min_temp)
        hi = min(room.max_temp, num(attrs.get("max_temp")) or room.max_temp)
        return {
            "id": room.id,
            "name": room.name,
            "subtitle": room.subtitle,
            "connected": self.ha.connected.is_set(),
            "time_zone": str(self.tz),
            "climate": {
                "available": bool(cl) and cl.get("state") not in ("unavailable", "unknown"),
                "hvac_mode": cl.get("state"),
                "hvac_modes": attrs.get("hvac_modes") or [],
                "preset_mode": attrs.get("preset_mode"),
                "preset_modes": attrs.get("preset_modes") or [],
                "hvac_action": attrs.get("hvac_action"),
                "heating_on": heating_on,
                "action_known": action_known,
                "current": current,
                "target": num(attrs.get("temperature")),
                "min": lo,
                "max": hi,
                "step": room.step,
                "unit": "°C",
            },
            "allow_mode_change": room.allow_mode_change,
            "humidity": state_num(hum),
            "outdoor": state_num(out),
            "lead_minutes": self.lead_minutes(room),
            "schedule_days": self.options.schedule_days,
            "events": [dict(e, target=self.event_target_for(room.id, e)) if not e["all_day"] else e
                       for e in self.schedules.get(room.id, [])],
            "help_text": self.options.help_text,
            "default_language": self.options.default_language,
            "holds": [HoldStore.public(h) for h in self.holds.for_room(room.id)],
            "hold_default_minutes": self.options.hold_default_minutes,
            "hold_max_hours": self.options.hold_max_hours,
            "default_target": min(max(self.options.default_target_temp, lo), hi),
            "view_only": self.view_only(room.id),
            **self._pause_view(room.id),
            "heat_cause": self.heat_causes.get(room.id),
            "maintenance": self.maintenance(room.id),
            "guest_presets": [
                {"key": key, "preset": preset, "on": attrs.get("preset_mode") == preset}
                for key, preset in self._guest_presets().items()
                if preset in (attrs.get("preset_modes") or [])
            ],
        }

    def _pause_view(self, room_id: str) -> dict:
        """For the room pages: the event running now (it can be paused) and its pause, if any."""
        now = datetime.now(self.tz)
        ev = self.event_now(room_id, now)
        p = self.pause_for(room_id, now)
        return {
            "event_now": {"summary": ev["summary"], "start": ev["start"], "end": ev["end"],
                          "target": self.event_target_for(room_id, ev),
                          "resume_below": round(self.event_target_for(room_id, ev) - PAUSE_RESUME_DROP, 1)} if ev else None,
            "pause": {k: p.get(k) for k in ("until", "end", "summary", "resume_below", "by", "at", "name")} if p else None,
        }

    # -------------------------------------------------------------- fan-out
    def watch(self, room_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=50)
        self._watchers[room_id].add(q)
        return q

    def unwatch(self, room_id: str, q: asyncio.Queue) -> None:
        self._watchers[room_id].discard(q)

    def broadcast(self, room_id: str, message: dict) -> None:
        for q in list(self._watchers.get(room_id, ())):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(message)

    def broadcast_all(self, message: dict) -> None:
        for rid in list(self._watchers):
            self.broadcast(rid, message)

    def watcher_count(self, room_id: str) -> int:
        return len(self._watchers.get(room_id, ()))

    # ---------------------------------------------------------------- actions
    def _check_rate(self, room_id: str, client: str) -> None:
        now = time.monotonic()
        last = self._last_change.get(room_id, 0)
        if now - last < self.options.rate_limit_seconds:
            raise RateLimited("room")
        window = self._client_changes[client]
        while window and now - window[0] > 3600:
            window.popleft()
        if len(window) >= self.options.max_changes_per_hour:
            raise RateLimited("client")
        self._last_change[room_id] = now
        window.append(now)

    async def set_temperature(self, room_id: str, value: float, client: str, admin: bool = False) -> float:
        room = self.rooms[room_id]
        if not room.climate:
            raise HAError("no_climate", "room has no thermostat")
        st = self.states.get(room.climate) or {}
        attrs = st.get("attributes") or {}
        target = clamp_setpoint(room, value, attrs, FINE_STEP if admin else None)
        if not admin:
            self._check_rate(room_id, client)
        elif self.holds.active(room_id):
            # Manual heating runs: the admin's room setting is only saved, for when it ends.
            saved = self.defaults.get(room_id) or {}
            self.audit.write(room=room_id, action="default_temperature", old=saved.get("temperature"), new=target, client=client)
            self.defaults.update(
                room_id,
                temperature=target,
                hvac_mode=saved.get("hvac_mode") or (st.get("state") if st.get("state") in modes_of(attrs) else None),
            )
            self.broadcast(room_id, {"type": "room", "room": self.snapshot(room_id)})
            return target
        old = attrs.get("temperature")
        data: dict = {"temperature": target}
        mode = None if admin else self._heat_mode(room)
        if mode:  # thermostat is off: a change from the guest page switches heating on
            data["hvac_mode"] = mode
        await self.ha.call_service("climate", "set_temperature", data, entity_id=room.climate)
        self.audit.write(room=room_id, action="set_temperature", old=old, new=target, client=client)
        if admin:
            saved = self.defaults.get(room_id) or {}
            self.defaults.update(
                room_id,
                temperature=target,
                hvac_mode=saved.get("hvac_mode") or (st.get("state") if st.get("state") in modes_of(attrs) else None),
            )
        hold = self.holds.active(room_id)
        if hold:
            hold["target"] = target
            self.holds.save()
        elif not admin:  # staff changes from the admin page are not switched off by a timer
            # A change from the page is manual heating: it switches itself off later.
            now = datetime.now(self.tz)
            self.holds.add(room_id, now, self._default_end(room_id, now), target, "manual", True)
        self.broadcast(room_id, {"type": "room", "room": self.snapshot(room_id)})
        return target

    # ------------------------------------------------------------ manual heating
    def _event_running(self, room_id: str, at: datetime) -> dict | None:
        """Event that is preconditioning or in progress at `at`."""
        for ev in self.schedules.get(room_id, []):
            if ev["all_day"]:
                continue
            pre = datetime.fromisoformat(ev["precondition_start"] or ev["start"])
            if pre <= at < datetime.fromisoformat(ev["end"]):
                return ev
        return None

    def _default_end(self, room_id: str, now: datetime) -> datetime:
        end = now + timedelta(minutes=self.options.hold_default_minutes)
        ev = self._event_running(room_id, now)
        if ev and datetime.fromisoformat(ev["end"]) > end:
            end = datetime.fromisoformat(ev["end"])
        return end

    def _limit_end(self, start: datetime, end: datetime) -> datetime:
        if end <= start:
            raise HoldError("end_before_start")
        if end - start > timedelta(hours=self.options.hold_max_hours):
            raise HoldError("too_long")
        return end

    def _heat_mode(self, room: Room) -> str | None:
        st = self.states.get(room.climate or "") or {}
        modes = (st.get("attributes") or {}).get("hvac_modes") or []
        if st.get("state") not in (None, "off", "unavailable", "unknown"):
            return None  # already on
        for m in ("heat", "heat_cool", "auto"):
            if m in modes:
                return m
        return None

    async def _apply_on(self, room: Room, target: float | None, step: float | None = None) -> float | None:
        """Switch heating on: heat mode if off, the Încălzire preset (home) when the thermostat has it,
        and the temperature if one was chosen (None = the preset's own temperature). Nothing while the room's
        boiler is blocked for maintenance."""
        if self.room_blocked(room.id):
            return None
        st = self.states.get(room.climate or "") or {}
        attrs = st.get("attributes") or {}
        mode = self._heat_mode(room)
        heat_preset = self.options.guest_preset_heat
        has_preset = heat_preset in (attrs.get("preset_modes") or [])
        if has_preset:
            if mode:
                await self.ha.call_service("climate", "set_hvac_mode", {"hvac_mode": mode}, entity_id=room.climate)
                mode = None
            if attrs.get("preset_mode") != heat_preset:
                await self.ha.call_service("climate", "set_preset_mode", {"preset_mode": heat_preset}, entity_id=room.climate)
            if target is None:
                return None
        if target is None:
            cur = attrs.get("temperature")
            target = float(cur) if isinstance(cur, (int, float)) and st.get("state") != "off" else self.options.default_target_temp
        target = clamp_setpoint(room, target, attrs, step)
        data: dict = {"temperature": target}
        if mode:
            data["hvac_mode"] = mode
        await self.ha.call_service("climate", "set_temperature", data, entity_id=room.climate)
        return target

    async def _apply_off(self, room: Room, reason: str) -> None:
        if self.room_blocked(room.id):
            return  # the thermostat is already off for maintenance
        now = datetime.now(self.tz)
        if self._event_running(room.id, now):
            self.audit.write(room=room.id, action="hold_end_kept_for_event", client="timer")
            return
        if await self._apply_eco(room, reason):  # thermostats mode: the room's own Eco temperature
            return
        eco = self.options.guest_preset_eco
        attrs = (self.states.get(room.climate or "") or {}).get("attributes") or {}
        if self.options.manual_end == "eco" and eco in (attrs.get("preset_modes") or []):
            mode = self._heat_mode(room)
            if mode:
                await self.ha.call_service("climate", "set_hvac_mode", {"hvac_mode": mode}, entity_id=room.climate)
            await self.ha.call_service("climate", "set_preset_mode", {"preset_mode": eco}, entity_id=room.climate)
            self.audit.write(room=room.id, action="hold_end_eco", new=eco, reason=reason, client="timer")
            return
        await self._restore(room, reason)

    def thermostat_mode(self, room_id: str) -> bool:
        """The room's boiler is in thermostats mode: the room's own thermostat heats it (see controller.py)."""
        link = self.topology.link(room_id)
        return bool(link and link.boiler and self.control.boiler(link.boiler)["mode"] == "thermostats")

    async def _apply_eco(self, room: Room, reason: str) -> bool:
        """Thermostats mode: between events the room's thermostat holds its Eco temperature, if it has one."""
        eco = self.maintain_temp(room.id)
        link = self.topology.link(room.id)
        if eco is None or not room.climate or not self.thermostat_mode(room.id) or (link and link.category == "none"):
            return False
        st = self.states.get(room.climate) or {}
        if st.get("state") in (None, "unavailable", "unknown"):
            return False
        mode = next((m for m in ("heat", "heat_cool", "auto") if m in modes_of(st.get("attributes") or {})), None)
        if mode is None:
            return False
        temp = clamp_setpoint(room, eco, st.get("attributes") or {}, FINE_STEP)
        await self.ha.call_service("climate", "set_temperature", {"hvac_mode": mode, "temperature": temp}, entity_id=room.climate)
        self.audit.write(room=room.id, action="restore_eco", new=temp, reason=reason, client="timer")
        return True

    async def apply_eco_now(self, room_id: str) -> None:
        """Eco just set on a room in thermostats mode: put it on the thermostat unless something else runs there."""
        room = self.rooms.get(room_id)
        now = datetime.now(self.tz)
        if room is None or self.holds.active(room_id) or self.pause_for(room_id, now) or self._event_running(room_id, now):
            return
        try:
            if await self._apply_eco(room, "eco_set"):
                self.broadcast(room_id, {"type": "room", "room": self.snapshot(room_id)})
        except HAError as err:
            _LOGGER.warning("Cannot set Eco on %s: %s", room.climate, err)

    async def _restore(self, room: Room, reason: str) -> None:
        """Back to the room's admin-page settings; without any, off or setback per the options.
        In thermostats mode a room with an Eco temperature goes back to that instead. Nothing while the
        room's boiler is blocked: its thermostat stays off until the boiler is unblocked."""
        if self.room_blocked(room.id):
            return
        if await self._apply_eco(room, reason):
            return
        st = self.states.get(room.climate or "") or {}
        default = self.defaults.get(room.id)
        if default and default.get("hvac_mode") in modes_of(st.get("attributes") or {}):
            mode, temp = default["hvac_mode"], default.get("temperature")
            preset = default.get("preset_mode") or ""
            if preset not in ((st.get("attributes") or {}).get("preset_modes") or []):
                preset = ""
            if mode == "off":
                await self.ha.call_service("climate", "set_hvac_mode", {"hvac_mode": "off"}, entity_id=room.climate)
            elif preset and preset != "none":
                # The preset first, then the saved temperature: the thermostat's own preset target
                # (e.g. 16 °C for away) must not replace what was chosen on the admin page.
                await self.ha.call_service("climate", "set_hvac_mode", {"hvac_mode": mode}, entity_id=room.climate)
                await self.ha.call_service("climate", "set_preset_mode", {"preset_mode": preset}, entity_id=room.climate)
                if isinstance(temp, (int, float)):
                    temp = clamp_setpoint(room, temp, st.get("attributes") or {}, FINE_STEP)
                    await self.ha.call_service("climate", "set_temperature", {"temperature": temp}, entity_id=room.climate)
                self.audit.write(room=room.id, action="restore_default", new=temp, mode=mode, preset=preset, reason=reason, client="timer")
                return
            else:
                if preset == "none" and (st.get("attributes") or {}).get("preset_mode") not in (None, "none"):
                    await self.ha.call_service("climate", "set_preset_mode", {"preset_mode": "none"}, entity_id=room.climate)
                data: dict = {"hvac_mode": mode}
                if isinstance(temp, (int, float)):
                    data["temperature"] = clamp_setpoint(room, temp, st.get("attributes") or {}, FINE_STEP)
                    await self.ha.call_service("climate", "set_temperature", data, entity_id=room.climate)
                else:
                    await self.ha.call_service("climate", "set_hvac_mode", data, entity_id=room.climate)
            self.audit.write(room=room.id, action="restore_default", new=temp, mode=mode, reason=reason, client="timer")
            return
        modes = modes_of(st.get("attributes") or {})
        if self.options.hold_end_action == "off" and "off" in modes:
            await self.ha.call_service("climate", "set_hvac_mode", {"hvac_mode": "off"}, entity_id=room.climate)
            self.audit.write(room=room.id, action="heating_off", reason=reason, client="timer")
        else:
            await self.ha.call_service(
                "climate", "set_temperature", {"temperature": self.options.setback_temp}, entity_id=room.climate
            )
            self.audit.write(room=room.id, action="setback", new=self.options.setback_temp, reason=reason, client="timer")

    async def hold_action(self, room_id: str, data: dict, client: str, admin: bool = False) -> dict:
        """Manual heating from the room page, or from the admin page (``admin``: no rate limit, 0.1 °C steps)."""
        room = self.rooms[room_id]
        step = FINE_STEP if admin else None

        def check_rate() -> None:
            if not admin:
                self._check_rate(room_id, client)

        now = datetime.now(self.tz)
        action = data.get("action")
        if action in ("pause", "resume"):
            check_rate()
            if action == "pause":
                await self._pause(room, data, client, now)
            elif self.pauses.get(room_id) is None:
                raise HoldError("not_paused")
            else:
                await self._resume(room, "manual", client, now)
            snap = self.snapshot(room_id)
            self.broadcast(room_id, {"type": "room", "room": snap})
            return snap
        if not room.climate:
            raise HAError("no_climate", "room has no thermostat")
        active = self.holds.active(room_id)

        def target_from(value) -> float:
            if value is None:
                st = self.states.get(room.climate) or {}
                cur = (st.get("attributes") or {}).get("temperature")
                if st.get("state") not in (None, "off") and isinstance(cur, (int, float)):
                    return float(cur)
                return self.options.default_target_temp
            return float(value)

        def end_from(start: datetime) -> datetime:
            if data.get("until"):
                return self._limit_end(start, parse_hhmm(data["until"], now, self.tz, after=start))
            if data.get("minutes") is not None:
                minutes = int(data["minutes"])
                if minutes < 5:
                    raise HoldError("too_short")
                return self._limit_end(start, start + timedelta(minutes=minutes))
            return self._default_end(room_id, start)

        if action == "start":
            check_rate()
            end = end_from(now)
            chosen = data.get("temperature")
            applied = await self._apply_on(room, float(chosen) if chosen is not None else None, step)
            target = applied if applied is not None else target_from(None)
            if active:
                self.holds.remove(active["id"])
            self.pauses.remove(room_id)  # manual heating ends a "warm enough" pause
            hold = self.holds.add(room_id, now, end, target, "manual", True)
            self.audit.write(room=room_id, action="heating_on", new=target, until=hold["end"], client=client)
        elif action in ("extend", "until"):
            if not active:
                raise HoldError("no_active")
            start = datetime.fromisoformat(active["start"])
            if action == "extend":
                new_end = datetime.fromisoformat(active["end"]) + timedelta(minutes=int(data.get("minutes", 60)))
            else:
                new_end = parse_hhmm(data.get("until"), now, self.tz)
            active["end"] = self._limit_end(start, new_end).isoformat()
            self.holds.save()
            self.audit.write(room=room_id, action="heating_until", until=active["end"], client=client)
        elif action == "stop":
            if not active:
                raise HoldError("no_active")
            check_rate()
            self.holds.remove(active["id"])
            await self._apply_off(room, "stopped")
        elif action == "plan":
            start = parse_hhmm(data.get("start"), now, self.tz)
            end = self._limit_end(start, parse_hhmm(data.get("until") or data.get("end"), now, self.tz, after=start))
            if start - now > timedelta(hours=24):
                raise HoldError("too_far")
            self.holds.check_planned(room_id, start, end)
            st = self.states.get(room.climate) or {}
            target = clamp_setpoint(room, target_from(data.get("temperature")), st.get("attributes") or {}, step)
            self.holds.add(room_id, start, end, target, "planned", False)
            self.audit.write(room=room_id, action="heating_planned", new=target, start=start.isoformat(), until=end.isoformat(), client=client)
        elif action == "target":
            # Admin page: change the temperature of the running manual heating, keeping its end.
            if not admin:
                raise HoldError("bad_action")
            if not active:
                raise HoldError("no_active")
            target = await self._apply_on(room, float(data["temperature"]), step)
            active["target"] = target
            self.holds.save()
            self.audit.write(room=room_id, action="heating_target", new=target, until=active["end"], client=client)
        elif action == "cancel":
            hold = next((h for h in self.holds.for_room(room_id) if h["id"] == data.get("id") and not h.get("active")), None)
            if not hold:
                raise HoldError("not_found")
            self.holds.remove(hold["id"])
            self.audit.write(room=room_id, action="heating_plan_cancelled", client=client)
        else:
            raise HoldError("bad_action")
        snap = self.snapshot(room_id)
        self.broadcast(room_id, {"type": "room", "room": snap})
        return snap

    async def hold_loop(self) -> None:
        while True:
            await asyncio.sleep(15)
            if not (self.ready and self.ha.connected.is_set()):
                continue
            try:
                await self.process_holds()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Manual heating timer failed")
            try:
                await self.apartments_tick()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Apartments timer failed")

    async def process_holds(self) -> None:
        now = datetime.now(self.tz)
        for hold in list(self.holds.holds):
            room = self.rooms.get(hold["room"])
            if room is None or not room.climate:
                continue
            start = datetime.fromisoformat(hold["start"])
            end = datetime.fromisoformat(hold["end"])
            changed = False
            if not hold.get("active") and start <= now < end:
                current = self.holds.active(room.id)
                if current:
                    self.holds.remove(current["id"])
                await self._apply_on(room, hold["target"])
                hold["active"] = True
                self.holds.save()
                self.audit.write(room=room.id, action="heating_on", new=hold["target"], until=hold["end"], client="plan")
                changed = True
            if now >= end:
                self.holds.remove(hold["id"])
                if hold.get("active"):
                    await self._apply_off(room, "timer")
                changed = True
            if changed:
                self.broadcast(room.id, {"type": "room", "room": self.snapshot(room.id)})
        await self._process_pauses(now)
        await self._process_event_starts(now)
        if self.options.restore_after_events:
            await self._process_event_ends(now)

    async def _process_event_starts(self, now: datetime) -> None:
        """Boilers in active or thermostats mode: when an event's preheat starts, its room thermostat goes to
        the event's target (Încălzire preset where there is one). In active mode that shows what the boiler is
        heating for; in thermostats mode it is what makes the room heat. Done once per event (again if its
        target changes); manual heating wins."""
        for room_id, room in self.rooms.items():
            link = self.topology.link(room_id)
            if not room.climate or not link or link.category != "event" or not link.boiler:
                continue
            if self.control.boiler(link.boiler)["mode"] not in THERMOSTAT_MODES or self.holds.active(room_id) or self.pause_for(room_id, now):
                continue
            ev = self._event_running(room_id, now)
            if ev is None:
                continue
            key = (room_id, ev["start"], ev["summary"])
            target = self.event_target_for(room_id, ev)
            if self._event_targets.get(key) == target:
                continue
            st = self.states.get(room.climate) or {}
            if st.get("state") in (None, "unavailable", "unknown"):
                continue
            self._event_targets[key] = target
            applied = await self._apply_on(room, target, FINE_STEP)
            self.audit.write(room=room_id, action="event_on", new=applied if applied is not None else target,
                             summary=ev["summary"], client="controller")
            self.broadcast(room_id, {"type": "room", "room": self.snapshot(room_id)})
        for key in [k for k in self._event_targets if datetime.fromisoformat(k[1]) < now - timedelta(days=1)]:
            del self._event_targets[key]

    async def _process_event_ends(self, now: datetime) -> None:
        """When a calendar event's heating ends (or the event is removed), go back to the room defaults."""
        current: dict[tuple, dict] = {}
        for room_id, events in self.schedules.items():
            for ev in events:
                if ev["all_day"]:
                    continue
                key = (room_id, ev["start"], ev["summary"])
                current[key] = ev
                if datetime.fromisoformat(ev["precondition_start"] or ev["start"]) <= now < datetime.fromisoformat(ev["end"]):
                    self._running_events[key] = ev
        for key, ev in list(self._running_events.items()):
            latest = current.get(key, ev)
            ended = now >= datetime.fromisoformat(latest["end"])
            removed = key not in current and room_id_has_schedule(self.schedules, key[0])
            if removed and not ended:
                # A calendar that reloads answers with no events for a few minutes (P07, 14.12.2026 09:00-09:10):
                # a running event counts as deleted only once it has been missing for EVENT_GONE_MINUTES.
                first = self._missing_events.setdefault(key, now)
                if now - first < timedelta(minutes=EVENT_GONE_MINUTES):
                    continue
            self._missing_events.pop(key, None)
            if not (ended or removed):
                continue
            del self._running_events[key]
            self._event_targets.pop(key, None)  # if it comes back, its target is set again
            room = self.rooms.get(key[0])
            if room is None or not room.climate:
                continue
            if self.holds.active(room.id) or self._event_running(room.id, now):
                continue  # manual heating or the next event takes over
            await self._restore(room, "event_end" if ended else "event_removed")
            self.broadcast(room.id, {"type": "room", "room": self.snapshot(room.id)})

    async def set_mode(self, room_id: str, mode: str, client: str, admin: bool = False) -> str:
        room = self.rooms[room_id]
        if not room.climate or not (room.allow_mode_change or admin):
            raise PermissionError("mode change not allowed")
        st = self.states.get(room.climate) or {}
        modes = (st.get("attributes") or {}).get("hvac_modes") or []
        if mode not in modes:
            raise ValueError("unsupported mode")
        if not admin and mode == "off":
            raise PermissionError("only the admin page can turn a thermostat off")
        if not admin:
            self._check_rate(room_id, client)
        await self.ha.call_service("climate", "set_hvac_mode", {"hvac_mode": mode}, entity_id=room.climate)
        self.audit.write(room=room_id, action="set_hvac_mode", old=st.get("state"), new=mode, client=client)
        if admin:
            saved = self.defaults.get(room_id) or {}
            target = saved.get("temperature")
            if target is None:
                target = (st.get("attributes") or {}).get("temperature")
            self.defaults.update(room_id, hvac_mode=mode, temperature=target if isinstance(target, (int, float)) else None)
        active = self.holds.active(room_id)
        if mode == "off" and active:
            self.holds.remove(active["id"])
        self.broadcast(room_id, {"type": "room", "room": self.snapshot(room_id)})
        return mode

    def _heating_on(self, room: Room, cl: dict, current: float | None) -> tuple[bool, bool]:
        """Is the room being heated right now? A reported hvac_action of "heating", or the room's circuit
        open for this room (and its valve, if it has one, open)."""
        attrs = cl.get("attributes") or {}
        action = attrs.get("hvac_action")
        if action == "heating":
            return True, True
        if self.thermostat_mode(room.id):  # the boiler is always on: only the thermostat (or its relay) tells
            return self.thermostat_heats(room.id), True
        if self.circuit_heats(room.id):
            return True, True
        return False, bool(action)

    def thermostat_heats(self, room_id: str) -> bool:
        """Thermostats mode: the room's thermostat reports heating; without an hvac_action, its relay is on."""
        room, link = self.rooms.get(room_id), self.topology.link(room_id)
        if room is None or link is None or link.category == "none":
            return False
        st = self.states.get(room.climate or "") or {}
        if st.get("state") in (None, "off", "unavailable", "unknown"):
            return False
        action = (st.get("attributes") or {}).get("hvac_action")
        if action is not None:
            return action == "heating"
        return bool(link.valve and is_valve_open(self.states.get(link.valve)))

    def circuit_heats(self, room_id: str) -> bool:
        """The boiler heats this room now: its circuit is open and the last decision asked for this room.
        In thermostats mode the circuit is always on: the room's thermostat tells instead."""
        if self.thermostat_mode(room_id):
            return self.thermostat_heats(room_id)
        link = self.topology.link(room_id)
        if not link or not link.circuit or link.category == "none" or not is_circuit_open(self.states.get(link.circuit)):
            return False
        if link.valve and link.valve in self.states and not is_valve_open(self.states.get(link.valve)):
            return False
        d = self.decisions.get(link.circuit)
        if d is None or not d.open:
            return False
        return room_id in {n.room for n in d.rooms if n.heat} or room_id in str(d.detail).split(", ")

    def event_target_for(self, room_id: str, ev: dict) -> float:
        """An event's target in this room: its own, else the room's comfort (Instalație), else the default."""
        link = self.topology.link(room_id)
        return float(event_target(ev, link)) if link else float(ev["target"])

    def view_only(self, room_id: str) -> bool:
        return bool((self.access.get(room_id) or {}).get("view_only"))

    def set_view_only(self, room_id: str, value: bool) -> None:
        self.access.update(room_id, view_only=bool(value))
        self.audit.write(room=room_id, action="view_only" if value else "changes_allowed", client="admin")
        self.broadcast(room_id, {"type": "room", "room": self.snapshot(room_id)})

    def _guest_presets(self) -> dict[str, str]:
        return {"heat": self.options.guest_preset_heat, "eco": self.options.guest_preset_eco}

    async def guest_preset(self, room_id: str, key: str, client: str) -> dict:
        """Room page buttons: Încălzire (home preset) starts manual heating, Eco (away preset) ends it.
        Guests can never turn the thermostat off; that stays on the admin page."""
        room = self.rooms[room_id]
        if not room.climate:
            raise HAError("no_climate", "room has no thermostat")
        preset = self._guest_presets().get(key)
        st = self.states.get(room.climate) or {}
        attrs = st.get("attributes") or {}
        if not preset or preset not in (attrs.get("preset_modes") or []):
            raise ValueError("unsupported preset")
        self._check_rate(room_id, client)
        mode = self._heat_mode(room)
        if mode:  # thermostat is off: both buttons switch heating on
            await self.ha.call_service("climate", "set_hvac_mode", {"hvac_mode": mode}, entity_id=room.climate)
        await self.ha.call_service("climate", "set_preset_mode", {"preset_mode": preset}, entity_id=room.climate)
        self.audit.write(room=room_id, action="guest_preset", old=attrs.get("preset_mode"), new=preset, client=client)
        active = self.holds.active(room_id)
        now = datetime.now(self.tz)
        if key == "heat" and not active:
            target = attrs.get("temperature")
            target = float(target) if isinstance(target, (int, float)) else self.options.default_target_temp
            self.holds.add(room_id, now, self._default_end(room_id, now), target, "manual", True)
        elif key == "eco" and active:
            self.holds.remove(active["id"])  # Eco is the guest's way of "turning off"
        snap = self.snapshot(room_id)
        self.broadcast(room_id, {"type": "room", "room": snap})
        return snap

    async def set_preset(self, room_id: str, preset: str, client: str) -> str:
        """Admin page: thermostat preset (away, eco, comfort, ...). Remembered as part of the room settings."""
        room = self.rooms[room_id]
        if not room.climate:
            raise PermissionError("no thermostat")
        st = self.states.get(room.climate) or {}
        attrs = st.get("attributes") or {}
        if preset not in (attrs.get("preset_modes") or []):
            raise ValueError("unsupported preset")
        saved = self.defaults.get(room_id) or {}
        if self.holds.active(room_id):
            # Manual heating runs: only saved, applied when it ends.
            self.audit.write(room=room_id, action="default_preset", old=saved.get("preset_mode"), new=preset, client=client)
        else:
            await self.ha.call_service("climate", "set_preset_mode", {"preset_mode": preset}, entity_id=room.climate)
            self.audit.write(room=room_id, action="set_preset", old=attrs.get("preset_mode"), new=preset, client=client)
        if isinstance(saved.get("temperature"), (int, float)) and not self.holds.active(room_id):
            # The room's saved temperature stays the target; the preset alone would bring its own.
            temp = clamp_setpoint(room, saved["temperature"], attrs, FINE_STEP)
            await self.ha.call_service("climate", "set_temperature", {"temperature": temp}, entity_id=room.climate)
        mode = saved.get("hvac_mode") or (st.get("state") if st.get("state") in modes_of(attrs) else None)
        self.defaults.update(room_id, preset_mode=preset, hvac_mode=mode)
        self.broadcast(room_id, {"type": "room", "room": self.snapshot(room_id)})
        return preset

    # ------------------------------------------------------------------ tokens
    def room_for_token(self, token: str) -> str | None:
        return self.tokens.resolve(token, self.rooms.keys())

    def room_url(self, room_id: str) -> str:
        return f"{self.options.public_url}{self.options.base_path}/{self.tokens.token_for(room_id)}"

    def set_pin(self, room_id: str, pin: str | None) -> None:
        self.pins.set_pin(room_id, pin)
        self.audit.write(room=room_id, action="pin_set" if pin else "pin_removed", client="admin")
        # Phones holding a session for the old PIN must enter the new one.
        self.broadcast(room_id, {"type": "reauth"})
