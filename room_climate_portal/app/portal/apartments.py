"""Apartments: the residents' own thermostats (Tuya, through Local Tuya), apart from the building's heating.

Each apartment has a thermostat (a climate entity from Local Tuya) and its own code, QR code and PIN,
in a namespace of their own: an apartment code never opens a room page and the other way round.
Nothing here is linked to the building's boilers, circuits or calendars.

The resident's page (and the admin's card) can:

* change the target temperature, and switch between modes:
  - program: the thermostat runs its weekly program itself (Tuya ``mode = program``, HA ``auto``),
  - comfort / away: a fixed temperature (HA ``heat``); away can end at a chosen time, back to program,
  - off: the thermostat is off; its own anti-freeze and the frost guard below still protect the apartment;
* edit the weekly program: 7 days (Monday first) x 4 periods, each a start time and a temperature. It is
  written to the thermostat (dp 37, ``week_program2``) with ``localtuya.set_dp``, so the thermostat keeps
  running it when Home Assistant or the add-on is down;
* turn the child lock on or off (dp 40).

The admin also sets the apartment's frost point: no target or program temperature can be lower, it is written
to the thermostat as its lowest settable temperature (dp 26, with anti-freeze dp 10 on), and the frost guard
switches the thermostat on at the frost point when the apartment gets colder (then back off when it is warm
again, if the resident had turned it off). Gas consumption and its cost (today / this month, from sensors the admin
picks, e.g. the add-on's sensor.facturare_*) are shown to the residents only when the admin enables it.

Stored in /data/apartments.json: {apartment id: settings}. Codes in /data/apartment_tokens.json, PINs in
/data/apartment_pins.json.
"""
from __future__ import annotations

import base64
import json
import re
import time
from datetime import datetime
from pathlib import Path

from .tokens import slugify

DAYS = 7
PERIODS = 4
MIN_TEMP, MAX_TEMP = 5.0, 35.0
DEFAULT_FROST = 7.0
DEFAULT_PIN = "1998"
GUARD_HYSTERESIS = 2.0  # the frost guard lets a resident's "off" take over again this much above the frost point
ACCESS = ("on", "view", "off")
MODES = ("program", "manual", "comfort", "away", "off")
DEFAULT_MANUAL = 21.0  # the Manual button's temperature until one is chosen
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

# Factory program of the PNI CT36 PRO: work days 07:00 22, 08:30 19, 17:00 22, 22:00 19; weekend from 08:00.
DEFAULT_PROGRAM = (
    [[["07:00", 22.0], ["08:30", 19.0], ["17:00", 22.0], ["22:00", 19.0]] for _ in range(5)]
    + [[["08:00", 22.0], ["08:30", 22.0], ["17:00", 22.0], ["22:00", 19.0]] for _ in range(2)]
)


class ApartmentError(ValueError):
    """A change the page or the admin asked for that cannot be done; the message is shown as is."""


def encode_program(days: list) -> str:
    """[[["HH:MM", temp] x 4] x 7] -> base64 of dp 37: per period hour, minute, temp x 10 (2 bytes, big endian)."""
    out = bytearray()
    for day in days:
        for start, temp in day:
            h, m = (int(x) for x in start.split(":"))
            out += bytes((h, m)) + int(round(float(temp) * 10)).to_bytes(2, "big")
    return base64.b64encode(bytes(out)).decode()


def decode_program(value: str) -> list:
    raw = base64.b64decode(value)
    if len(raw) != DAYS * PERIODS * 4:
        raise ApartmentError("Programul citit de pe termostat nu are formatul așteptat.")
    days = []
    for d in range(DAYS):
        day = []
        for p in range(PERIODS):
            b = raw[(d * PERIODS + p) * 4:(d * PERIODS + p + 1) * 4]
            day.append([f"{b[0]:02d}:{b[1]:02d}", int.from_bytes(b[2:4], "big") / 10])
        days.append(day)
    return days


def check_temp(value, frost: float) -> float:
    try:
        t = round(float(value) * 2) / 2
    except (TypeError, ValueError):
        raise ApartmentError("Temperatură invalidă.")
    if t != t:
        raise ApartmentError("Temperatură invalidă.")
    lo = max(MIN_TEMP, frost)
    if not lo <= t <= MAX_TEMP:
        raise ApartmentError(f"Temperatura trebuie să fie între {lo:g} și {MAX_TEMP:g} °C.")
    return t


def check_program(days, frost: float) -> list:
    """7 days x 4 periods, start times in order within a day, temperatures at or above the frost point."""
    if not isinstance(days, list) or len(days) != DAYS:
        raise ApartmentError("Programul trebuie să aibă 7 zile.")
    out = []
    for d, day in enumerate(days):
        if not isinstance(day, list) or len(day) != PERIODS:
            raise ApartmentError("Fiecare zi are 4 perioade.")
        prev = -1
        clean = []
        for start, temp in day:
            m = TIME_RE.match(str(start).strip())
            if not m:
                raise ApartmentError("Oră invalidă în program.")
            minutes = int(m.group(1)) * 60 + int(m.group(2))
            if minutes <= prev:
                raise ApartmentError("În fiecare zi, orele perioadelor trebuie să fie în ordine.")
            prev = minutes
            clean.append([f"{int(m.group(1)):02d}:{m.group(2)}", check_temp(temp, frost)])
        out.append(clean)
    return out


class ApartmentStore:
    """Apartment settings: name, thermostat, Tuya id, frost point, comfort/away, access, gas sensors."""

    def __init__(self, path: Path):
        self._path = path
        self.data: dict[str, dict] = {}
        if path.exists():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                self.data = {}

    def ids(self) -> list[str]:
        return sorted(self.data, key=lambda i: (self.data[i].get("name") or i).lower())

    def get(self, apt_id: str) -> dict | None:
        return self.data.get(apt_id)

    def add(self, name: str, climate: str, tuya_id: str) -> str:
        base = slugify(name) or "apartament"
        apt_id, n = base, 2
        while apt_id in self.data:
            apt_id, n = f"{base}-{n}", n + 1
        self.data[apt_id] = {
            "name": name.strip(), "climate": climate, "tuya_id": tuya_id, "frost_temp": DEFAULT_FROST,
            "comfort_temp": 22.0, "away_temp": 16.0, "intent": None, "away_until": None, "guard": False,
            "access": "on", "gas_enabled": False, "gas_today": "", "gas_month": "", "cost_today": "", "cost_month": "", "program": DEFAULT_PROGRAM,
            "program_at": None,
        }
        self.save()
        return apt_id

    def update(self, apt_id: str, **values) -> dict:
        self.data[apt_id].update(values)
        self.save()
        return self.data[apt_id]

    def remove(self, apt_id: str) -> None:
        self.data.pop(apt_id, None)
        self.save()

    def save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._path)


INTENT_GRACE_S = 15  # a mode just chosen counts while the thermostat confirms it


def mode_of(apt: dict, state: dict | None, now: float | None = None) -> str:
    """The mode to show: off / program from the thermostat; comfort or away when the add-on set them
    (and the thermostat still holds that temperature)."""
    intent = apt.get("intent")
    fresh = intent and (now or time.time()) - float(apt.get("intent_at") or 0) < INTENT_GRACE_S
    if fresh:
        return intent
    s = (state or {}).get("state")
    if s == "off":
        return "off"
    if s == "auto":
        return "program"
    target = ((state or {}).get("attributes") or {}).get("temperature")
    if intent in ("comfort", "away") and target is not None and float(target) == float(apt.get(f"{intent}_temp", -1)):
        return intent
    return "manual"


def parse_until(value, tz) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        raise ApartmentError("Data de întoarcere nu e validă.")
    return dt if dt.tzinfo else dt.replace(tzinfo=tz)


# ---------------------------------------------------------------------- history (HA recorder)
HISTORY_MAX_DAYS = 400  # "Tot": as far back as the recorder keeps
HISTORY_MAX_POINTS = 1500  # the room temperature line is thinned past this (min and max per slice kept)


def history_series(rows: list[dict], start_ms: int, end_ms: int) -> dict:
    """A thermostat's recorder rows (compressed: s, a, lc, lu in seconds) as the chart's series: room temperature
    [[ms, °C]], target [[ms, °C or None when off]] (changes only) and heating intervals [[from, to]]."""
    def ts(row):
        return int(float(row.get("lu") or row.get("lc") or 0) * 1000)
    # Before the start only the last row counts (the state at the start), and nothing after the end.
    before = [r for r in rows if ts(r) < start_ms]
    rows = before[-1:] + [r for r in rows if start_ms <= ts(r) <= end_ms]
    cur: list = []
    target: list = []
    heating: list = []
    heat_from = None
    last_target = object()
    attrs: dict = {}
    for row in rows:
        t = max(ts(row), start_ms)
        if "a" in row:
            attrs = row.get("a") or {}
        state = row.get("s")
        if state in ("unavailable", "unknown"):
            if heat_from is not None:
                heating.append([heat_from, t]); heat_from = None
            continue
        c = attrs.get("current_temperature")
        if isinstance(c, (int, float)):
            if not cur or cur[-1][1] != c:
                cur.append([t, round(float(c), 2)])
        tg = None if state == "off" else attrs.get("temperature")
        tg = round(float(tg), 2) if isinstance(tg, (int, float)) else None
        if tg != last_target:
            target.append([t, tg]); last_target = tg
        on = state != "off" and attrs.get("hvac_action") == "heating"
        if on and heat_from is None:
            heat_from = t
        elif not on and heat_from is not None:
            heating.append([heat_from, t]); heat_from = None
    if heat_from is not None:
        heating.append([heat_from, end_ms])
    first = max(ts(rows[0]), start_ms) if rows else None
    return {"start": start_ms, "end": end_ms, "first": first, "cur": thin(cur, start_ms, end_ms), "target": target, "heating": heating}


def thin(points: list, start_ms: int, end_ms: int, limit: int = HISTORY_MAX_POINTS) -> list:
    """At most about `limit` points: per time slice its first, lowest and highest value (in time order)."""
    if len(points) <= limit:
        return points
    slices = max(1, limit // 3)
    width = max(1, (end_ms - start_ms) / slices)
    out, bucket, key = [], [], None
    def flush():
        if not bucket:
            return
        keep = {id(bucket[0]): bucket[0], id(min(bucket, key=lambda p: p[1])): min(bucket, key=lambda p: p[1]),
                id(max(bucket, key=lambda p: p[1])): max(bucket, key=lambda p: p[1])}
        out.extend(sorted(keep.values(), key=lambda p: p[0]))
    for pt in points:
        k = int((pt[0] - start_ms) // width)
        if k != key:
            flush(); bucket, key = [], k
        bucket.append(pt)
    flush()
    return out
