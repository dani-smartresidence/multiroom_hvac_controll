"""Billing per unit: the boiler's gas shared out by each unit's heat meter, per day and per month.

Source: Home Assistant's long-term statistics (the "change" of each sensor per day), which HA keeps for
good and which already handle counter resets (the Ariston gas counter restarts every day). Every day's gas
is shared by the heat each unit's meter counted that same day; a month is the sum of its days. A day with
gas but no counted heat is shared like the month (or, with no heat in the month at all, like the meters'
totals) and is marked as estimated. Live figures use each unit's heat power (kW) and an assumed efficiency.
"""
from __future__ import annotations

import calendar
import re
from datetime import datetime, timedelta, tzinfo

GAS_ENTITY = "sensor.apartamente_ariston_central_heating_gas_consumption"
GAS_LAST_MONTH = "sensor.apartamente_ariston_gas_consumption_for_heating_last_month"
PRICE_ENTITY = "number.apartamente_ariston_gas_cost"
EFFICIENCY = 0.9  # assumed boiler efficiency for the live gas estimate

UNITS = (
    {"id": "201", "name": "201 Apartament 1", "heat": "sensor.apartament1_heating_energy", "power": "sensor.apartament1_power"},
    {"id": "202", "name": "202 Apartament 2", "heat": "sensor.apartament2_heating_energy", "power": "sensor.apartament2_power"},
    {"id": "203", "name": "203 Apartament 3", "heat": "sensor.apartament3_heating_energy", "power": "sensor.apartament3_power"},
    {"id": "204", "name": "204 Garsonieră 1", "heat": "sensor.garsoniera1_heating_energy", "power": "sensor.garsoniera1_power"},
    {"id": "205", "name": "205 Garsonieră 2", "heat": "sensor.garsoniera2_heating_energy", "power": "sensor.garsoniera2_power"},
)
UNIT_IDS = tuple(u["id"] for u in UNITS)
STATISTIC_IDS = (GAS_ENTITY, *(u["heat"] for u in UNITS))


def _num(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def previous_month(month: str) -> str:
    year, mon = (int(x) for x in month.split("-"))
    return f"{year - 1}-12" if mon == 1 else f"{year}-{mon - 1:02d}"


def month_bounds(month: str, tz: tzinfo) -> tuple[datetime, datetime]:
    """Local midnight of the month's first day, and of the next month's first day."""
    year, mon = (int(x) for x in month.split("-"))
    start = datetime(year, mon, 1, tzinfo=tz)
    end = datetime(year + (mon == 12), 1 if mon == 12 else mon + 1, 1, tzinfo=tz)
    return start, end


def _row_day(row: dict, tz: tzinfo) -> str:
    start = row.get("start")
    if isinstance(start, (int, float)):  # epoch milliseconds (current HA)
        moment = datetime.fromtimestamp(start / 1000, tz)
    else:  # ISO string (older HA)
        moment = datetime.fromisoformat(str(start)).astimezone(tz)
    return moment.date().isoformat()


async def fetch_daily(ha, start: datetime, end: datetime, tz: tzinfo) -> dict[str, dict[str, float]]:
    """kWh per day for every billing statistic: {entity: {"YYYY-MM-DD": kWh}}. A negative change (a meter set
    back by hand) counts as 0."""
    result = await ha.call({
        "type": "recorder/statistics_during_period",
        "start_time": start.isoformat(), "end_time": end.isoformat(),
        "statistic_ids": list(STATISTIC_IDS), "period": "day", "types": ["change"], "units": {"energy": "kWh"},
    }, timeout=60)
    daily: dict[str, dict[str, float]] = {}
    for entity, rows in (result or {}).items():
        days = daily.setdefault(entity, {})
        for row in rows:
            change = _num(row.get("change"))
            if change is not None:
                day = _row_day(row, tz)
                days[day] = days.get(day, 0.0) + max(change, 0.0)
    return daily


async def fetch_months(ha, tz: tzinfo, until: datetime) -> list[str]:
    """Months (newest first) in which the gas or any heat meter has statistics."""
    result = await ha.call({
        "type": "recorder/statistics_during_period",
        "start_time": datetime(2020, 1, 1, tzinfo=tz).isoformat(), "end_time": until.isoformat(),
        "statistic_ids": list(STATISTIC_IDS), "period": "month", "types": ["change"], "units": {"energy": "kWh"},
    }, timeout=60)
    months = {_row_day(row, tz)[:7] for rows in (result or {}).values() for row in rows}
    return sorted(months, reverse=True)


def build_report(month: str, daily: dict[str, dict[str, float]], states: dict, months: list[str], current: str) -> dict:
    """The bill of one month from the daily statistics. ``current`` is the calendar month now."""

    def state_num(entity: str) -> float | None:
        return _num((states.get(entity) or {}).get("state"))

    price = state_num(PRICE_ENTITY)
    price_known = price is not None
    price = price or 0.0

    gas_days = {d: v for d, v in (daily.get(GAS_ENTITY) or {}).items() if d.startswith(month)}
    heat_days = {u["id"]: {d: v for d, v in (daily.get(u["heat"]) or {}).items() if d.startswith(month)} for u in UNITS}
    month_heat = {uid: sum(days.values()) for uid, days in heat_days.items()}
    month_heat_total = sum(month_heat.values())

    # How a day with gas but no counted heat is shared: like the month, else like the meters' totals.
    if month_heat_total > 0:
        fallback = {uid: month_heat[uid] / month_heat_total for uid in UNIT_IDS}
        fallback_from = "lunar"
    else:
        totals = {u["id"]: state_num(u["heat"]) or 0.0 for u in UNITS}
        grand = sum(totals.values())
        fallback = {uid: (totals[uid] / grand if grand > 0 else 0.0) for uid in UNIT_IDS}
        fallback_from = "total"

    year, mon = (int(x) for x in month.split("-"))
    all_days = [f"{month}-{d:02d}" for d in range(1, calendar.monthrange(year, mon)[1] + 1)]
    days_out = []
    unit_gas = {uid: 0.0 for uid in UNIT_IDS}
    estimated_days = 0
    for day in all_days:
        gas = gas_days.get(day, 0.0)
        heat = {uid: heat_days[uid].get(day, 0.0) for uid in UNIT_IDS}
        heat_total = sum(heat.values())
        if day not in gas_days and heat_total == 0:
            continue  # no data for this day at all
        if heat_total > 0:
            shares, estimated = {uid: heat[uid] / heat_total for uid in UNIT_IDS}, False
        else:
            shares, estimated = fallback, gas > 0
        estimated_days += estimated
        units_day = {}
        for uid in UNIT_IDS:
            g = gas * shares[uid]
            unit_gas[uid] += g
            units_day[uid] = {"heat_kwh": heat[uid], "share": shares[uid], "gas_kwh": g, "cost": g * price}
        days_out.append({"day": day, "gas_kwh": gas, "heat_kwh": heat_total, "cost": gas * price,
                         "estimated": estimated, "units": units_day})

    gas_total = sum(gas_days.values())
    gas_source = "statistici Home Assistant"
    if gas_total <= 0 and month == previous_month(current):
        last_month = state_num(GAS_LAST_MONTH)
        if last_month is not None and last_month > 0:
            gas_total, gas_source = last_month, "Ariston, luna trecută"
            unit_gas = {uid: last_month * fallback[uid] for uid in UNIT_IDS}
    if gas_total <= 0:
        gas_source = "lipsă date"

    units = []
    live_kw_total = 0.0
    for u in UNITS:
        power = state_num(u["power"]) or 0.0
        live_kw_total += power
        g = unit_gas[u["id"]]
        units.append({
            "id": u["id"],
            "name": u["name"],
            "heat_kwh": month_heat[u["id"]],
            "share": g / gas_total if gas_total > 0 else fallback[u["id"]],
            "gas_kwh": g,
            "cost": g * price,
            "power_kw": power,
            "live_rate": power / EFFICIENCY * price,
        })

    return {
        "month": month,
        "current": current,
        "months": sorted(set(months) | {current}, reverse=True),
        "price": price,
        "price_known": price_known,
        "efficiency": EFFICIENCY,
        "fallback_from": fallback_from,
        "estimated_days": estimated_days,
        "gas_kwh": gas_total,
        "gas_source": gas_source,
        "gas_cost": gas_total * price,
        "live_gas_kw": live_kw_total / EFFICIENCY,
        "live_rate": live_kw_total / EFFICIENCY * price,
        "units": units,
        "days": days_out,
    }


def unit_of(report: dict, unit_id: str) -> dict | None:
    return next((u for u in report["units"] if u["id"] == unit_id), None)


def months_until(now: datetime) -> datetime:
    """End bound for fetch_months: the start of tomorrow, so today's partial month is included."""
    return (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def unit_sensors(report: dict, today: str, month_start: str, day_start: str) -> list[tuple[str, str, dict]]:
    """HA sensors per unit from this month's report: gas (kWh) and cost (RON), today and this month.

    sensor.facturare_<apartament1|...>_gaz_azi / _gaz_luna / _cost_azi / _cost_luna, for the Energy dashboard,
    the residents' pages (picked in the admin's Apartments tab) or any card. ``*_start`` are ISO times (last_reset).
    """
    day = next((d for d in report["days"] if d["day"] == today), None)
    out = []
    for u in UNITS:
        obj = u["heat"].split(".", 1)[1].removesuffix("_heating_energy")
        m = unit_of(report, u["id"]) or {}
        d = (day or {}).get("units", {}).get(u["id"]) or {}
        common = {"unit": u["id"], "month": report["month"], "price": report["price"], "source": report["gas_source"]}
        rows = (
            ("gaz_azi", d.get("gas_kwh", 0.0), "kWh", "energy", "mdi:fire", "gaz azi", day_start),
            ("gaz_luna", m.get("gas_kwh", 0.0), "kWh", "energy", "mdi:fire", "gaz luna aceasta", month_start),
            ("cost_azi", d.get("cost", 0.0), "RON", "monetary", "mdi:cash", "cost încălzire azi", day_start),
            ("cost_luna", m.get("cost", 0.0), "RON", "monetary", "mdi:cash", "cost încălzire luna aceasta", month_start),
        )
        for key, value, unit, dc, icon, label, reset in rows:
            out.append((f"sensor.facturare_{obj}_{key}", f"{value:.2f}", {
                **common, "unit_of_measurement": unit, "device_class": dc, "state_class": "total", "last_reset": reset,
                "icon": icon, "friendly_name": f"{u['name']} {label}",
                **({"share": round(m.get("share", 0.0), 4)} if key.endswith("luna") else {}),
            }))
    return out


SENSOR_RE = re.compile(r"^sensor\.facturare_([a-z0-9_]+?)_(?:gaz|cost)_(?:azi|luna)$")


def unit_for_sensors(entities) -> str | None:
    """The billing unit (201...) of the first sensor.facturare_* among ``entities`` (an apartment's gas sensors)."""
    for e in entities:
        m = SENSOR_RE.match(e or "")
        if m:
            u = next((u for u in UNITS if u["heat"] == f"sensor.{m.group(1)}_heating_energy"), None)
            if u:
                return u["id"]
    return None


def unit_month(report: dict, unit_id: str) -> dict:
    """One unit's share of a month's report: totals and its days (what a resident's page shows)."""
    u = unit_of(report, unit_id)
    if u is None:
        raise KeyError(unit_id)
    return {
        "month": report["month"], "current": report["current"], "months": report["months"],
        "unit": unit_id, "name": u["name"], "price": report["price"], "price_known": report["price_known"],
        "gas_kwh": round(u["gas_kwh"], 2), "cost": round(u["cost"], 2), "share": round(u["share"], 4),
        "estimated_days": sum(1 for d in report["days"] if d["estimated"]),
        "days": [{"day": d["day"], "gas_kwh": round(d["units"][unit_id]["gas_kwh"], 2),
                  "cost": round(d["units"][unit_id]["cost"], 2), "estimated": d["estimated"]} for d in report["days"]],
    }
