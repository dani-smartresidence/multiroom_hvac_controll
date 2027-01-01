"""Billing per unit: the boiler gas shared out by each unit's heat meter, monthly and live.

The boiler's gas counter (kWh, reset every day by Ariston) and every unit's heat meter (kWh, total) are
added up per calendar month in /data/billing.db whenever they change, so monthly figures exist from the
day this add-on starts. A unit's share of the gas is its share of the heat its meter counted that month.
Live figures use each unit's heat power (kW) and an assumed boiler efficiency.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

GAS_ENTITY = "sensor.apartamente_ariston_central_heating_gas_consumption"
GAS_LAST_MONTH = "sensor.apartamente_ariston_gas_consumption_for_heating_last_month"
PRICE_ENTITY = "number.apartamente_ariston_gas_cost"
EFFICIENCY = 0.9  # assumed boiler efficiency for the live gas estimate

UNITS = (
    {"name": "201 Apartament 1", "heat": "sensor.apartament1_heating_energy", "power": "sensor.apartament1_power"},
    {"name": "202 Apartament 2", "heat": "sensor.apartament2_heating_energy", "power": "sensor.apartament2_power"},
    {"name": "203 Apartament 3", "heat": "sensor.apartament3_heating_energy", "power": "sensor.apartament3_power"},
    {"name": "204 Garsonieră 1", "heat": "sensor.garsoniera1_heating_energy", "power": "sensor.garsoniera1_power"},
    {"name": "205 Garsonieră 2", "heat": "sensor.garsoniera2_heating_energy", "power": "sensor.garsoniera2_power"},
)
TRACKED = frozenset({GAS_ENTITY, *(u["heat"] for u in UNITS)})

SCHEMA = """
CREATE TABLE IF NOT EXISTS last (entity TEXT PRIMARY KEY, value REAL NOT NULL);
CREATE TABLE IF NOT EXISTS monthly (
    month TEXT NOT NULL,
    entity TEXT NOT NULL,
    kwh REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (month, entity)
);
"""


def _num(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def previous_month(month: str) -> str:
    year, mon = (int(x) for x in month.split("-"))
    return f"{year - 1}-12" if mon == 1 else f"{year}-{mon - 1:02d}"


class Billing:
    """Turns counter readings into kWh per month. A counter that goes down has been reset, so the new
    reading is the whole increase since the reset."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.executescript(SCHEMA)
        self._last = dict(self._db.execute("SELECT entity, value FROM last"))

    def observe(self, entity: str, value, month: str) -> None:
        reading = _num(value)
        if entity not in TRACKED or reading is None:
            return
        prev = self._last.get(entity)
        if prev is not None and reading == prev:
            return
        if prev is None:
            delta = 0.0  # first reading: nothing is known about what was used before it
        elif reading >= prev:
            delta = reading - prev
        else:
            delta = reading  # counter reset
        self._last[entity] = reading
        with self._db:
            self._db.execute(
                "INSERT INTO last (entity, value) VALUES (?, ?) "
                "ON CONFLICT(entity) DO UPDATE SET value = excluded.value",
                (entity, reading),
            )
            if delta > 0:
                self._db.execute(
                    "INSERT INTO monthly (month, entity, kwh) VALUES (?, ?, ?) "
                    "ON CONFLICT(month, entity) DO UPDATE SET kwh = kwh + excluded.kwh",
                    (month, entity, delta),
                )

    def months(self) -> list[str]:
        return [row[0] for row in self._db.execute("SELECT DISTINCT month FROM monthly ORDER BY month DESC")]

    def totals(self, month: str) -> dict[str, float]:
        return dict(self._db.execute("SELECT entity, kwh FROM monthly WHERE month = ?", (month,)))

    def close(self) -> None:
        self._db.close()


def build_report(month: str, monthly: dict[str, float], states: dict, months: list[str], current: str) -> dict:
    """The bill for one month. ``monthly`` holds kWh per entity for that month, ``states`` the HA states,
    ``current`` the calendar month now (used to know when Ariston's "last month" figure applies)."""

    def state_of(entity: str) -> dict | None:
        return states.get(entity)

    price_state = state_of(PRICE_ENTITY)
    price = _num((price_state or {}).get("state"))
    price_known = price is not None
    price = price or 0.0

    heat_month = {u["name"]: monthly.get(u["heat"], 0.0) for u in UNITS}
    heat_total = sum(heat_month.values())
    if heat_total > 0:
        shares_from = "lunar"
        heat_used = heat_month
    else:
        # Nothing counted this month yet: share by the meters' totals instead, and say so.
        shares_from = "total"
        heat_used = {u["name"]: _num((state_of(u["heat"]) or {}).get("state")) or 0.0 for u in UNITS}
        heat_total = sum(heat_used.values())

    gas_kwh = monthly.get(GAS_ENTITY, 0.0)
    gas_source = "contor"
    if gas_kwh <= 0 and month == previous_month(current):
        last_month = _num((state_of(GAS_LAST_MONTH) or {}).get("state"))
        if last_month is not None:
            gas_kwh, gas_source = last_month, "Ariston, luna trecută"
    if gas_kwh <= 0 and gas_source == "contor":
        gas_source = "lipsă date"

    units = []
    live_kw_total = 0.0
    for u in UNITS:
        share = heat_used[u["name"]] / heat_total if heat_total > 0 else 0.0
        unit_gas = gas_kwh * share
        power = _num((state_of(u["power"]) or {}).get("state")) or 0.0
        live_kw_total += power
        units.append({
            "name": u["name"],
            "heat_kwh": heat_month[u["name"]],
            "heat_total_kwh": _num((state_of(u["heat"]) or {}).get("state")) or 0.0,
            "share": share,
            "gas_kwh": unit_gas,
            "cost": unit_gas * price,
            "power_kw": power,
            "live_rate": power / EFFICIENCY * price,
        })

    return {
        "month": month,
        "current": current,
        "months": months,
        "price": price,
        "price_known": price_known,
        "efficiency": EFFICIENCY,
        "shares_from": shares_from,
        "gas_kwh": gas_kwh,
        "gas_source": gas_source,
        "gas_cost": gas_kwh * price,
        "live_gas_kw": live_kw_total / EFFICIENCY,
        "live_rate": live_kw_total / EFFICIENCY * price,
        "units": units,
    }
