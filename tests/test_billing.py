"""Billing per unit: daily statistics to per-day and per-month shares of the gas, live rates and the PDFs."""
import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from portal.billing import (
    GAS_ENTITY, GAS_LAST_MONTH, PRICE_ENTITY, UNITS, build_report, fetch_daily, unit_sensors, fetch_months, month_bounds, previous_month,
)
from portal.billing_pdf import build_unit_pdf

TZ = ZoneInfo("Europe/Bucharest")
A, B = UNITS[0], UNITS[1]


def st(value):
    return {"state": str(value), "attributes": {}}


def states(price=0.5, totals=None, power=0.0, gas_last_month=None):
    out = {PRICE_ENTITY: st(price)} if price is not None else {}
    for u in UNITS:
        out[u["heat"]] = st((totals or {}).get(u["id"], 0.0))
        out[u["power"]] = st(power)
    if gas_last_month is not None:
        out[GAS_LAST_MONTH] = st(gas_last_month)
    return out


class FakeHA:
    def __init__(self, result):
        self.result, self.calls = result, []

    async def call(self, payload, timeout=30):
        self.calls.append(payload)
        return self.result


def ms(day: str) -> int:
    return int(datetime.fromisoformat(day + "T00:00:00").replace(tzinfo=TZ).timestamp() * 1000)


def test_fetch_daily_reads_changes_per_local_day():
    ha = FakeHA({
        GAS_ENTITY: [{"start": ms("2027-01-01"), "change": 113.5}, {"start": ms("2027-01-02"), "change": 66.0}],
        A["heat"]: [{"start": "2027-01-01T00:00:00+02:00", "change": 10.0}, {"start": ms("2027-01-02"), "change": -3.0}],
        B["heat"]: [{"start": ms("2027-01-02"), "change": None}],
    })
    start, end = month_bounds("2027-01", TZ)
    daily = asyncio.run(fetch_daily(ha, start, end, TZ))
    assert daily[GAS_ENTITY] == {"2027-01-01": 113.5, "2027-01-02": 66.0}
    assert daily[A["heat"]] == {"2027-01-01": 10.0, "2027-01-02": 0.0}  # a meter set back by hand counts as 0
    assert daily[B["heat"]] == {}
    call = ha.calls[0]
    assert call["type"] == "recorder/statistics_during_period" and call["period"] == "day" and call["types"] == ["change"]
    assert call["start_time"].startswith("2027-01-01T00:00:00") and call["end_time"].startswith("2027-02-01T00:00:00")


def test_fetch_months_lists_months_with_statistics():
    ha = FakeHA({GAS_ENTITY: [{"start": ms("2026-12-01")}, {"start": ms("2027-01-01")}], A["heat"]: [{"start": ms("2026-12-01")}]})
    assert asyncio.run(fetch_months(ha, TZ, datetime(2027, 1, 3, tzinfo=TZ))) == ["2027-01", "2026-12"]


def test_month_bounds_and_previous_month_wrap_the_year():
    start, end = month_bounds("2026-12", TZ)
    assert (start.month, end.year, end.month) == (12, 2027, 1)
    assert previous_month("2027-01") == "2026-12"


def test_each_day_gas_is_shared_by_that_day_heat():
    daily = {
        GAS_ENTITY: {"2027-01-01": 100.0, "2027-01-02": 50.0},
        A["heat"]: {"2027-01-01": 30.0},                           # day 1: A 75 %, B 25 %
        B["heat"]: {"2027-01-01": 10.0, "2027-01-02": 20.0},       # day 2: only B heated -> all of it
    }
    r = build_report("2027-01", daily, states(price=0.5), [], "2027-01")
    a, b = r["units"][0], r["units"][1]
    assert a["gas_kwh"] == pytest.approx(75.0) and b["gas_kwh"] == pytest.approx(25.0 + 50.0)
    assert a["cost"] == pytest.approx(37.5) and b["cost"] == pytest.approx(37.5)
    assert a["share"] == pytest.approx(0.5) and b["share"] == pytest.approx(0.5)   # share of the month's gas
    assert a["heat_kwh"] == 30.0 and b["heat_kwh"] == 30.0
    assert sum(u["cost"] for u in r["units"]) == pytest.approx(r["gas_cost"]) == pytest.approx(75.0)
    assert [d["day"] for d in r["days"]] == ["2027-01-01", "2027-01-02"]
    assert r["days"][1]["units"]["202"]["share"] == 1.0 and r["days"][1]["units"]["201"]["cost"] == 0
    assert r["estimated_days"] == 0


def test_a_day_with_gas_but_no_heat_uses_the_month_shares_and_is_marked():
    daily = {GAS_ENTITY: {"2027-01-01": 40.0, "2027-01-02": 60.0}, A["heat"]: {"2027-01-01": 3.0}, B["heat"]: {"2027-01-01": 1.0}}
    r = build_report("2027-01", daily, states(), [], "2027-01")
    day2 = r["days"][1]
    assert day2["estimated"] is True and r["estimated_days"] == 1 and r["fallback_from"] == "lunar"
    assert day2["units"]["201"]["gas_kwh"] == pytest.approx(45.0)   # 75 % of 60
    assert r["units"][0]["gas_kwh"] == pytest.approx(30.0 + 45.0)


def test_without_heat_in_the_month_the_meters_totals_are_used():
    daily = {GAS_ENTITY: {"2027-01-01": 150.0}}
    totals = {u["id"]: float(i + 1) for i, u in enumerate(UNITS)}  # 1..5 of 15
    r = build_report("2027-01", daily, states(totals=totals), [], "2027-01")
    assert r["fallback_from"] == "total" and r["estimated_days"] == 1
    assert r["units"][4]["gas_kwh"] == pytest.approx(150.0 * 5 / 15)


def test_previous_month_without_statistics_uses_ariston_last_month():
    daily = {A["heat"]: {"2026-12-10": 3.0}, B["heat"]: {"2026-12-10": 1.0}}
    r = build_report("2026-12", daily, states(gas_last_month=6443.0), [], "2027-01")
    assert r["gas_source"] == "Ariston, luna trecută" and r["gas_kwh"] == pytest.approx(6443.0)
    assert r["units"][0]["gas_kwh"] == pytest.approx(6443.0 * 0.75)


def test_no_gas_is_reported_as_missing():
    r = build_report("2027-01", {}, states(), [], "2027-01")
    assert r["gas_kwh"] == 0 and r["gas_source"] == "lipsă date" and r["days"] == []


def test_missing_price_is_flagged_not_guessed():
    r = build_report("2027-01", {GAS_ENTITY: {"2027-01-01": 10.0}, A["heat"]: {"2027-01-01": 1.0}}, states(price=None), [], "2027-01")
    assert r["price_known"] is False and r["gas_cost"] == 0 and r["units"][0]["gas_kwh"] == pytest.approx(10.0)


def test_live_rate_uses_power_efficiency_and_price():
    r = build_report("2027-01", {}, states(price=0.356, power=0.9), [], "2027-01")
    assert r["units"][0]["live_rate"] == pytest.approx(0.9 / 0.9 * 0.356)
    assert r["live_gas_kw"] == pytest.approx(5.0) and r["live_rate"] == pytest.approx(5 * 0.356)


def test_months_always_include_the_current_one():
    r = build_report("2027-01", {}, states(), ["2026-12"], "2027-01")
    assert r["months"] == ["2027-01", "2026-12"]


def test_unit_pdf_is_one_unit_and_rejects_unknown_units():
    daily = {GAS_ENTITY: {"2027-01-01": 120.0, "2027-01-02": 80.0}, A["heat"]: {"2027-01-01": 10.0}, B["heat"]: {"2027-01-01": 5.0}}
    r = build_report("2027-01", daily, states(), [], "2027-01")
    data = build_unit_pdf(r, "201", datetime(2027, 1, 31, 12, tzinfo=TZ))
    assert data.startswith(b"%PDF") and len(data) > 1000
    with pytest.raises(KeyError):
        build_unit_pdf(r, "999", datetime(2027, 1, 31, 12, tzinfo=TZ))


def test_unit_sensors_publish_today_and_month_per_unit():
    daily = {
        GAS_ENTITY: {"2027-01-01": 100.0, "2027-01-02": 50.0},
        A["heat"]: {"2027-01-01": 30.0},
        B["heat"]: {"2027-01-01": 10.0, "2027-01-02": 20.0},
    }
    r = build_report("2027-01", daily, states(price=0.5), [], "2027-01")
    rows = {e: (v, a) for e, v, a in unit_sensors(r, "2027-01-02", "2027-01-01T00:00:00+02:00", "2027-01-02T00:00:00+02:00")}
    assert len(rows) == 4 * len(UNITS)
    assert rows["sensor.facturare_apartament1_gaz_luna"][0] == "75.00"
    assert rows["sensor.facturare_apartament1_gaz_azi"][0] == "0.00"
    assert rows["sensor.facturare_apartament2_gaz_azi"][0] == "50.00"
    v, a = rows["sensor.facturare_apartament2_cost_luna"]
    assert v == "37.50" and a["unit_of_measurement"] == "RON" and a["device_class"] == "monetary"
    assert a["last_reset"] == "2027-01-01T00:00:00+02:00" and a["share"] == 0.5
    assert rows["sensor.facturare_garsoniera1_cost_azi"][1]["last_reset"] == "2027-01-02T00:00:00+02:00"
