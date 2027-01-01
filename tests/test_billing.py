"""Billing per unit: counters to monthly kWh, the shares of gas, live rates and the PDF."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from portal.billing import GAS_ENTITY, GAS_LAST_MONTH, PRICE_ENTITY, UNITS, Billing, build_report, previous_month
from portal.billing_pdf import build_pdf


def st(value):
    return {"state": str(value), "attributes": {}}


@pytest.fixture
def billing(tmp_path):
    b = Billing(tmp_path / "billing.db")
    yield b
    b.close()


def test_first_reading_is_not_usage_and_increases_are(billing):
    heat = UNITS[0]["heat"]
    billing.observe(heat, 100.0, "2027-01")   # first reading: baseline only
    billing.observe(heat, 103.5, "2027-01")
    billing.observe(heat, 103.5, "2027-01")   # unchanged: nothing
    billing.observe(heat, 105.0, "2027-02")
    assert billing.totals("2027-01") == {heat: pytest.approx(3.5)}
    assert billing.totals("2027-02") == {heat: pytest.approx(1.5)}


def test_daily_reset_counts_the_new_reading(billing):
    # The Ariston gas counter goes back to 0 at midnight: the increase after the reset is the new reading.
    billing.observe(GAS_ENTITY, 90.0, "2027-01")
    billing.observe(GAS_ENTITY, 0.0, "2027-01")
    billing.observe(GAS_ENTITY, 12.0, "2027-01")
    assert billing.totals("2027-01")[GAS_ENTITY] == pytest.approx(12.0)


def test_ignores_untracked_and_bad_values(billing):
    billing.observe("sensor.other", 5.0, "2027-01")
    billing.observe(UNITS[0]["heat"], "unavailable", "2027-01")
    billing.observe(UNITS[0]["heat"], None, "2027-01")
    assert billing.totals("2027-01") == {}


def test_last_reading_survives_a_restart(tmp_path):
    path = tmp_path / "billing.db"
    first = Billing(path)
    first.observe(UNITS[1]["heat"], 50.0, "2027-01")
    first.observe(UNITS[1]["heat"], 52.0, "2027-01")
    first.close()
    second = Billing(path)
    second.observe(UNITS[1]["heat"], 55.0, "2027-01")  # 3 kWh used since the last stored reading
    assert second.totals("2027-01")[UNITS[1]["heat"]] == pytest.approx(5.0)
    second.close()


def test_previous_month_wraps_the_year():
    assert previous_month("2027-01") == "2026-12"
    assert previous_month("2027-03") == "2027-02"


def _states(heat_total, power_kw=0.0, price=0.356, gas_last_month=None):
    states = {PRICE_ENTITY: st(price)}
    for u in UNITS:
        states[u["heat"]] = st(heat_total.get(u["heat"], 0.0))
        states[u["power"]] = st(power_kw)
    if gas_last_month is not None:
        states[GAS_LAST_MONTH] = st(gas_last_month)
    return states


def test_monthly_cost_is_shared_by_the_heat_each_unit_counted():
    heat = {UNITS[0]["heat"]: 30.0, UNITS[1]["heat"]: 10.0}  # 75 % and 25 % of the month's heat
    report = build_report("2027-01", {**heat, GAS_ENTITY: 200.0}, _states({}, price=0.5), ["2027-01"], "2027-01")
    a1, a2 = report["units"][0], report["units"][1]
    assert a1["share"] == pytest.approx(0.75) and a2["share"] == pytest.approx(0.25)
    assert a1["gas_kwh"] == pytest.approx(150.0)
    assert a1["cost"] == pytest.approx(75.0)          # 150 kWh × 0,5 RON
    assert a2["cost"] == pytest.approx(25.0)
    assert sum(u["cost"] for u in report["units"]) == pytest.approx(report["gas_cost"]) == pytest.approx(100.0)
    assert report["shares_from"] == "lunar" and report["gas_source"] == "contor"


def test_without_counted_heat_the_meters_totals_are_used_and_said_so():
    totals = {u["heat"]: float(i + 1) for i, u in enumerate(UNITS)}  # 1..5 → shares 1/15 ... 5/15
    report = build_report("2027-01", {GAS_ENTITY: 150.0}, _states(totals), ["2027-01"], "2027-01")
    assert report["shares_from"] == "total"
    assert report["units"][4]["share"] == pytest.approx(5 / 15)


def test_previous_month_without_counter_uses_ariston_last_month():
    report = build_report("2026-12", {}, _states({}, gas_last_month=6443.0), ["2026-12"], "2027-01")
    assert report["gas_kwh"] == pytest.approx(6443.0)
    assert report["gas_source"] == "Ariston, luna trecută"


def test_no_gas_data_is_reported_as_missing():
    report = build_report("2027-01", {}, _states({}), ["2027-01"], "2027-01")
    assert report["gas_kwh"] == 0 and report["gas_source"] == "lipsă date"


def test_live_rate_uses_power_efficiency_and_price():
    states = _states({}, power_kw=0.9, price=0.356)
    report = build_report("2027-01", {}, states, ["2027-01"], "2027-01")
    unit = report["units"][0]
    assert unit["live_rate"] == pytest.approx(0.9 / 0.9 * 0.356)
    assert report["live_gas_kw"] == pytest.approx(5 * 0.9 / 0.9)
    assert report["live_rate"] == pytest.approx(5 * 0.356)


def test_missing_price_is_flagged_not_guessed():
    report = build_report("2027-01", {GAS_ENTITY: 10.0}, {}, ["2027-01"], "2027-01")
    assert report["price_known"] is False and report["gas_cost"] == 0


def test_pdf_is_a_pdf_document():
    tz = ZoneInfo("Europe/Bucharest")
    report = build_report("2027-01", {GAS_ENTITY: 120.0, UNITS[0]["heat"]: 10.0}, _states({UNITS[0]["heat"]: 10.0}),
                          ["2027-01"], "2027-01")
    data = build_pdf(report, datetime(2027, 1, 31, 12, 0, tzinfo=tz))
    assert data.startswith(b"%PDF")
    assert len(data) > 1000
