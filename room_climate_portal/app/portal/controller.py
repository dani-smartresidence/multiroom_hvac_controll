"""Switching the boiler circuits: open (preset Winter) when a room needs heat, close (Summer) otherwise.

Every boiler is in one of four modes, chosen on the admin page:

* shadow (default): decisions are computed and shown, nothing is sent to HA;
* active: decisions are sent. Switching a boiler to active turns off the HA automations listed as its
  "takeover" automations (they would fight the add-on); switching back to shadow turns them on again.
* blocked (maintenance): every circuit is kept closed whatever the rooms ask for, a circuit opened from
  elsewhere (the boiler panel, HA) is closed again at the next tick, and the room pages show the boiler's
  maintenance message instead of their controls. Takeover automations are off, as in active.
* thermostats: each room's thermostat (ESPHome) switches its own relay and asks the boiler for heat itself,
  so the add-on sends nothing to circuits or valves. It only sets each room's thermostat: the event's
  target from the room's preheat start, then the room's Eco temperature (else its after-event settings);
  manual heating and "warm enough" work as in active. Changes made on a thermostat are left alone.
  Decisions are still computed and shown, and takeover automations are off, as in active.

Once a minute each circuit is decided from its rooms:

* preheat: from the estimated start (model.py) until the event, until the room is at its target;
* event: while an event runs in a room on the circuit: on at target − ``hysteresis_minus``, off at target +
  ``hysteresis_plus`` (negative: off before the target, for rooms that keep warming after the boiler stops)
  (no sensor: open for the whole event);
* eco: between events a room is kept at its Eco temperature (``maintain``, set per room on the admin page);
* setback: before an event within ``setback_horizon_hours``, a room is kept above the lowest temperature
  from which preheating still fits in ``max_preheat_hours`` (model.setback_floor);
* paused: someone in the room (room page) or the admin stopped the heating of the running event: the room
  asks for nothing until the pause ends, unless it cools ``PAUSE_RESUME_DROP`` °C under the event's target;
* coast: heating stops ``coast`` minutes before an event ends, the time the room needs to lose
  ``coast_drop`` °C (model.coast_minutes), at most the last half of the event and only once the room
  has reached its target (target - ``hysteresis_minus``);
* test: a scheduled experiment (A: heat until the room is ``rise`` °C warmer or ``max_hours`` pass,
  then B: closed for ``cool_hours``) overrides everything.

``frost_temp`` no longer opens anything: a room below it is only shown in red and notified (core.py).

A circuit is switched at most once every ``min_switch_minutes``. Room valves
(parter relays) follow their room: open while that room needs heat, closed otherwise.

The add-on publishes ``sensor.heating_controller_heartbeat`` every minute; the watchdog blueprint turns
the takeover automations back on if it goes stale (add-on stopped or crashed).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .topology import RoomLink

OPEN_PRESET = "Winter"
CLOSED_PRESET = "Summer"
MODES = ("shadow", "active", "blocked", "thermostats")
COMMANDING = ("active", "blocked", "thermostats")  # modes in which the add-on acts (and takes over automations)
THERMOSTAT_MODES = ("active", "thermostats")  # modes in which the add-on sets room thermostats for events
HEARTBEAT_ENTITY = "sensor.heating_controller_heartbeat"
PAUSE_RESUME_DROP = 2.0  # °C under the event's target at which a paused room heats again


@dataclass
class RoomNeed:
    room: str
    heat: bool
    reason: str  # event | event_no_sensor | frost | setback | coast | paused | warm | idle | not_heated
    temp: float | None = None
    target: float | None = None
    floor: float | None = None  # setback floor, when one applies
    coast_min: float | None = None


@dataclass
class Decision:
    circuit: str
    boiler: str | None
    open: bool
    reason: str  # preheat | preheat_warm | event | event_no_sensor | frost | setback | coast | test_a | test_b | idle
    detail: str = ""
    rooms: list[RoomNeed] = field(default_factory=list)
    held: bool = False  # wants to switch but min_switch_minutes has not passed
    progress: dict | None = None  # preheat on track or late (core.Portal._track_preheat)

    def as_dict(self) -> dict:
        return {
            "circuit": self.circuit, "boiler": self.boiler, "open": self.open, "reason": self.reason,
            "detail": self.detail, "held": self.held, "progress": self.progress,
            "rooms": [r.__dict__ for r in self.rooms],
        }


def running_event(events: list[dict], now: datetime) -> dict | None:
    for ev in events:
        if not ev["all_day"] and datetime.fromisoformat(ev["start"]) <= now < datetime.fromisoformat(ev["end"]):
            return ev
    return None


def event_target(ev: dict, link: RoomLink) -> float:
    return ev["target"] if ev.get("target_set") or link.comfort is None else link.comfort


def band(hysteresis) -> tuple[float, float]:
    """(minus, plus) from a number (same both ways) or a (minus, plus) pair."""
    if isinstance(hysteresis, (int, float)):
        return float(hysteresis), float(hysteresis)
    return float(hysteresis[0]), float(hysteresis[1])


def wants_heat(temp: float, target: float, is_open: bool, hysteresis) -> bool:
    """Closed: start at target − minus. Open: keep heating until target + plus (plus < 0 stops before the target)."""
    minus, plus = band(hysteresis)
    return temp < target + plus if is_open else temp <= target - minus


def in_coast(ev: dict, now: datetime, coast_min: float) -> bool:
    """The early stop: at most the last half of the event, never before it starts. A learned slow cooling
    once gave P07 more than 130 min of coast for a 2 h event, so it stopped before the event began (14.12.2026)."""
    start, end = datetime.fromisoformat(ev["start"]), datetime.fromisoformat(ev["end"])
    window = min(timedelta(minutes=coast_min), (end - start) / 2)
    return now >= start and now >= end - window


def room_need(link: RoomLink, temp: float | None, events: list[dict], now: datetime, *, is_open: bool,
              hysteresis: float | tuple[float, float], coast_min: float = 0.0, floor: float | None = None,
              maintain: float | None = None, manual: float | None = None, paused: bool = False) -> RoomNeed:
    """What one room asks of its circuit right now (preheat is decided per circuit). ``maintain`` is the
    temperature the admin wants kept between events in this room; the higher of it and ``floor`` wins.
    ``manual`` is the target of manual heating running in the room (room page or admin page); ``paused``:
    the heating of the running event was stopped ("warm enough")."""
    if link.category == "none":
        return RoomNeed(link.room_id, False, "not_heated", temp)
    ev = running_event(events, now) if link.category == "event" else None
    if manual is not None and (ev is None or manual > event_target(ev, link)):
        if temp is None:
            return RoomNeed(link.room_id, True, "manual", None, manual)
        heat = wants_heat(temp, manual, is_open, hysteresis)
        if heat:
            return RoomNeed(link.room_id, True, "manual", temp, manual)
        if ev is None:
            return RoomNeed(link.room_id, False, "warm", temp, manual)
    if ev is None:
        keep, why = floor, "setback"
        if maintain is not None and (keep is None or maintain >= keep):
            keep, why = maintain, "maintain"
        if keep is not None and temp is not None and wants_heat(temp, keep, is_open, hysteresis):
            return RoomNeed(link.room_id, True, why, temp, keep, floor=keep)
        return RoomNeed(link.room_id, False, "idle", temp, floor=keep)
    target = event_target(ev, link)
    if paused and (temp is None or temp > target - PAUSE_RESUME_DROP):
        return RoomNeed(link.room_id, False, "paused", temp, target)
    if coast_min and in_coast(ev, now, coast_min) and (temp is None or temp >= target - band(hysteresis)[0]):
        return RoomNeed(link.room_id, False, "coast", temp, target, coast_min=coast_min)
    if temp is None:
        return RoomNeed(link.room_id, True, "event_no_sensor", None, target, coast_min=coast_min)
    heat = wants_heat(temp, target, is_open, hysteresis)
    return RoomNeed(link.room_id, heat, "event" if heat else "warm", temp, target, coast_min=coast_min)


def decide_circuit(circuit: str, boiler: str | None, needs: list[RoomNeed], estimate: dict | None, now_ts: int,
                   *, is_open: bool, hysteresis: float | tuple[float, float], preheat_temp: float | None) -> Decision:
    """Open for preheat, a running event, manual heating, the setback floor or a room's Eco temperature; closed otherwise."""
    for reason in ("event", "event_no_sensor", "manual", "setback", "maintain"):
        hit = [n for n in needs if n.heat and n.reason == reason]
        if hit:
            return Decision(circuit, boiler, True, reason, ", ".join(n.room for n in hit), needs)
    if estimate and estimate["start"] <= now_ts < estimate["event_start"] and estimate["lead_min"] > 0:
        target = estimate["target"]
        if preheat_temp is None:
            return Decision(circuit, boiler, True, "preheat", estimate["room"], needs)
        if wants_heat(preheat_temp, target, is_open, hysteresis):
            return Decision(circuit, boiler, True, "preheat", estimate["room"], needs)
        return Decision(circuit, boiler, False, "preheat_warm", estimate["room"], needs)
    coasting = [n for n in needs if n.reason == "coast"]
    if coasting:
        return Decision(circuit, boiler, False, "coast", ", ".join(n.room for n in coasting), needs)
    return Decision(circuit, boiler, False, "idle", "", needs)


def experiment_step(exp: dict, temp: float | None, now: int) -> tuple[dict, bool | None]:
    """Advance a test on one circuit. Returns the updated test and whether the circuit should be open
    (None: not started yet, or finished)."""
    exp = dict(exp)
    if now < exp["start"]:
        return exp, None
    if exp.get("phase") in (None, "wait"):
        exp.update(phase="A", a_start=now, t0=temp)
    if exp["phase"] == "A":
        rose = temp is not None and exp.get("t0") is not None and temp >= exp["t0"] + exp["rise"]
        if rose or now - exp["a_start"] >= exp["max_hours"] * 3600:
            exp.update(phase="B", b_start=now, a_end_reason="risen" if rose else "max_hours")
        else:
            return exp, True
    if exp["phase"] == "B":
        if now - exp["b_start"] >= exp["cool_hours"] * 3600:
            exp.update(phase="done", end=now)
            return exp, None
        return exp, False
    return exp, None


class ControlStore:
    """Per-boiler mode and takeover automations, and when the add-on last switched each circuit."""

    def __init__(self, path: Path):
        self._path = path
        self.data: dict = {"boilers": {}, "last_switch": {}, "experiments": {}, "experiment_log": []}
        if path.exists():
            try:
                self.data.update(json.loads(path.read_text(encoding="utf-8")))
            except ValueError:
                pass

    def boiler(self, boiler_id: str) -> dict:
        b = self.data["boilers"].get(boiler_id) or {}
        return {"mode": b.get("mode", "shadow"), "takeover": list(b.get("takeover") or []), "message": b.get("message") or ""}

    def set_boiler(self, boiler_id: str, mode: str | None = None, takeover: list[str] | None = None,
                   message: str | None = None) -> dict:
        b = self.boiler(boiler_id)
        if mode is not None:
            if mode not in MODES:
                raise ValueError("Mod necunoscut: alege Simulare, Activ, Termostate sau Blocat")
            b["mode"] = mode
        if message is not None:
            b["message"] = " ".join(str(message).split())[:300]
        if takeover is not None:
            if not all(isinstance(a, str) and a.startswith("automation.") for a in takeover):
                raise ValueError("Lista de preluare trebuie să conțină doar automatizări")
            b["takeover"] = sorted(set(takeover))
        self.data["boilers"][boiler_id] = b
        self._save()
        return b

    def last_switch(self, circuit: str) -> int | None:
        return self.data["last_switch"].get(circuit)

    def switched(self, circuit: str, ts: int) -> None:
        self.data["last_switch"][circuit] = ts
        self._save()

    # -------------------------------------------------------------- experiments
    def experiment(self, circuit: str) -> dict | None:
        return self.data.setdefault("experiments", {}).get(circuit)

    def set_experiment(self, circuit: str, exp: dict | None) -> None:
        exps = self.data.setdefault("experiments", {})
        if exp is None:
            exps.pop(circuit, None)
        else:
            exps[circuit] = exp
        self._save()

    def finish_experiment(self, circuit: str, exp: dict, status: str) -> None:
        self.data.setdefault("experiments", {}).pop(circuit, None)
        log = self.data.setdefault("experiment_log", [])
        log.append({**exp, "circuit": circuit, "status": status})
        del log[:-200]
        self._save()

    def experiment_note(self, circuit: str, start: int, end: int) -> str | None:
        """'Test A' / 'Test B' for a run that falls inside a test's phase."""
        tests = [dict(e, circuit=circuit) for c, e in self.data.get("experiments", {}).items() if c == circuit]
        for e in tests + [e for e in self.data.get("experiment_log", []) if e.get("circuit") == circuit]:
            a0, b0 = e.get("a_start"), e.get("b_start")
            b1 = e.get("end") or (b0 + e["cool_hours"] * 3600 if b0 else None)
            if a0 and a0 - 120 <= start < (b0 or a0 + e["max_hours"] * 3600):
                return "Test A"
            if b0 and b0 - 120 <= start < (b1 or end + 1):
                return "Test B"
        return None

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        tmp.replace(self._path)
