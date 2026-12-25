"""Linked heating: an event in one room also heats other rooms, each ready by the time the event starts.

The admin picks, for a room (e.g. P07 - Sala plen), which events count (``match``: the organizer written by the
calendar sync, ``Organizator: 001 Serviciu plen``, or a word of the title) and which other rooms they heat. For
each upcoming matching event the room list can be changed for that event only.

The linked rooms' events exist only in the add-on: they are built from the source room's calendar every time it
is read and are never written to a calendar, so the calendar sync (which rewrites the calendars every 10 minutes)
cannot remove them. When the source event goes away, so do they. Each linked room gets the event with its own
target (its Comfort) and its own preheat (estimated from its sensor and circuit like any event), so every room is
at its target when the event starts.

Stored in /data/linked.json: {"rules": {source room: {"match": str, "rooms": [room ids]}},
"events": {"<source room>|<event start>": [room ids]}}.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path


def event_key(source: str, start: str) -> str:
    return f"{source}|{start}"


def matches(ev: dict, match: str) -> bool:
    """The organizer equals ``match``, or the title or organizer contains it (case-insensitive)."""
    m = (match or "").strip().lower()
    if not m or ev.get("all_day"):
        return False
    owner = (ev.get("owner") or "").strip().lower()
    return owner == m or m in owner or m in (ev.get("summary") or "").lower()


class LinkedStore:
    def __init__(self, path: Path):
        self._path = path
        self.data: dict = {"rules": {}, "events": {}}
        if path.exists():
            try:
                self.data.update(json.loads(path.read_text(encoding="utf-8")))
            except ValueError:
                pass

    def rule(self, source: str) -> dict | None:
        return self.data["rules"].get(source)

    def set_rule(self, source: str, match: str, rooms: list[str]) -> dict | None:
        match = " ".join(str(match or "").split())
        rooms = [r for r in dict.fromkeys(rooms) if r != source]
        if not match and not rooms:
            self.data["rules"].pop(source, None)
            for k in [k for k in self.data["events"] if k.startswith(source + "|")]:
                del self.data["events"][k]
        else:
            self.data["rules"][source] = {"match": match, "rooms": rooms}
        self._save()
        return self.rule(source)

    def set_event(self, source: str, start: str, rooms: list[str] | None) -> None:
        """This event only: its own room list (None = back to the rule's rooms)."""
        key = event_key(source, start)
        if rooms is None:
            self.data["events"].pop(key, None)
        else:
            self.data["events"][key] = [r for r in dict.fromkeys(rooms) if r != source]
        self._save()

    def rooms_for(self, source: str, ev: dict) -> list[str]:
        rule = self.rule(source) or {}
        override = self.data["events"].get(event_key(source, ev["start"]))
        return list(override) if override is not None else list(rule.get("rooms") or [])

    def is_custom(self, source: str, ev: dict) -> bool:
        return event_key(source, ev["start"]) in self.data["events"]

    def prune(self, now: datetime) -> None:
        """Forget per-event room lists of events that ended more than a day ago."""
        old = [k for k in self.data["events"] if _start_of(k) and _start_of(k) < now - timedelta(days=2)]
        for k in old:
            del self.data["events"][k]
        if old:
            self._save()

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._path)


def _start_of(key: str) -> datetime | None:
    try:
        return datetime.fromisoformat(key.split("|", 1)[1])
    except (IndexError, ValueError):
        return None


def derive(calendar_events: dict[str, list[dict]], store: LinkedStore, names: dict[str, str],
           lead_for, default_target: float) -> dict[str, list[dict]]:
    """{room: [linked events]} from every source room's matching events. ``lead_for(room id)`` gives the
    room's fixed preheat (minutes), as for its own events. The target is each room's Comfort, else the
    add-on's default target, never the source event's own."""
    out: dict[str, list[dict]] = {}
    for source, rule in store.data["rules"].items():
        for ev in calendar_events.get(source, []):
            if not matches(ev, rule.get("match", "")):
                continue
            for rid in store.rooms_for(source, ev):
                if rid == source or rid not in names:
                    continue
                lead = lead_for(rid)
                start = datetime.fromisoformat(ev["start"])
                out.setdefault(rid, []).append({
                    **ev,
                    "summary": ev["summary"],
                    "target": default_target,
                    "target_set": False,  # each room heats to its own Comfort
                    "lead_minutes": lead,
                    "precondition_start": (start - timedelta(minutes=lead)).isoformat(),
                    "linked_from": source,
                    "linked_from_name": names.get(source, source),
                })
    return out
