import asyncio
from datetime import datetime, timedelta

import pytest

from portal.apartments import DEFAULT_PROGRAM, ApartmentError, check_program, decode_program, encode_program
from test_integration import env  # noqa: F401  (fixture)

# dp 37 as read from the PNI CT36 PRO in Apartament2 (Tuya cloud, 13.12.2026)
FACTORY = ("BwAA3AgeAL4RAADcFgAAvgcAANwIHgC+EQAA3BYAAL4HAADcCB4AvhEAANwWAAC+BwAA3AgeAL4RAADcFgAAvgcAANwIHgC+EQAA3BYAAL4"
           "IAADcCB4A3BEAANwWAAC+CAAA3AgeANwRAADcFgAAvg==")


def test_program_encoding_matches_the_thermostat():
    days = decode_program(FACTORY)
    assert days[0] == [["07:00", 22.0], ["08:30", 19.0], ["17:00", 22.0], ["22:00", 19.0]]
    assert days[6][0] == ["08:00", 22.0]
    assert days == DEFAULT_PROGRAM
    assert encode_program(days) == FACTORY


def test_program_checks():
    ok = check_program(DEFAULT_PROGRAM, 7.0)
    assert ok == DEFAULT_PROGRAM
    bad_order = [list(map(list, d)) for d in DEFAULT_PROGRAM]
    bad_order[2][1][0] = "06:00"
    with pytest.raises(ApartmentError):
        check_program(bad_order, 7.0)
    with pytest.raises(ApartmentError):
        check_program(DEFAULT_PROGRAM, 20.0)  # 19 °C periods under the frost point
    with pytest.raises(ApartmentError):
        check_program(DEFAULT_PROGRAM[:6], 7.0)
    rounded = [[["7:05", 21.3], ["08:30", 19.0], ["17:00", 22.0], ["22:00", 19.0]]] + DEFAULT_PROGRAM[1:]
    assert check_program(rounded, 7.0)[0][0] == ["07:05", 21.5]


async def add_thermostat(fake, entity="climate.apartament1", tuya="bf5ba24a5d28f053ef7wnh"):
    await fake.set_state(entity, "heat", {"hvac_modes": ["off", "heat", "auto"], "current_temperature": 22.4, "temperature": 21.5,
                                          "hvac_action": "idle", "min_temp": 5, "max_temp": 35, "friendly_name": "Apartament1"})
    await fake.set_state("sensor.ap1_gas_today", "1.25", {"unit_of_measurement": "m³", "friendly_name": "Gaz azi"})
    await fake.set_state("sensor.facturare_apartament1_cost_luna", "123.456", {"unit_of_measurement": "RON"})
    fake.entities.append({"entity_id": entity, "unique_id": f"local_{tuya}_1", "platform": "localtuya"})
    await asyncio.sleep(0.1)


async def test_apartment_page_and_admin(env):
    fake, portal, guest, admin = env
    await add_thermostat(fake)
    r = await admin.post("/api/apartments", json={"name": "Apartament 1", "climate": "climate.apartament1"})
    assert r.status == 200
    row = await r.json()
    apt_id = row["id"]
    assert row["tuya_id"] == "bf5ba24a5d28f053ef7wnh"  # found from Local Tuya's unique id
    assert row["pin_enabled"] and row["url"].startswith("https://climate.example.ro/camera/ap/")
    tok = portal.apt_tokens.token_for(apt_id)
    assert portal.room_for_token(tok) is None and portal.apt_for_token(portal.tokens.token_for("camera_101")) is None

    # Default PIN 1998.
    api = f"/camera/ap/api/{tok}"
    assert (await guest.get(api)).status == 401
    assert (await guest.post(api + "/pin", json={"pin": "0000"})).status == 403
    assert (await guest.post(api + "/pin", json={"pin": "1998"})).status == 200
    data = await (await guest.get(api)).json()
    assert data["current"] == 22.4 and data["mode"] == "manual" and data["frost_temp"] == 7.0 and data["gas"] is None
    assert (await guest.get(f"/camera/ap/{tok}")).status == 200
    assert (await guest.get(f"/camera/ap/api/nope-nope")).status == 404

    # Temperature: never under the frost point.
    r = await guest.post(api + "/action", json={"action": "temperature", "temperature": 6})
    assert r.status == 400 and "între 7" in (await r.json())["message"]
    r = await guest.post(api + "/action", json={"action": "temperature", "temperature": 23})
    assert r.status == 200 and fake.states["climate.apartament1"]["attributes"]["temperature"] == 23

    await asyncio.sleep(0.1)
    snap = await (await guest.get(api)).json()
    assert snap["mode"] == "manual" and snap["manual_temp"] == 23

    # Manual remembers its temperature: Comfort, then Manual again → back to 23 °C.
    portal._last_change.clear()
    await guest.post(api + "/action", json={"action": "mode", "mode": "comfort"})
    await asyncio.sleep(0.1)
    assert fake.states["climate.apartament1"]["attributes"]["temperature"] == 22
    portal._last_change.clear()
    r = await guest.post(api + "/action", json={"action": "mode", "mode": "manual"})
    assert r.status == 200
    await asyncio.sleep(0.1)
    assert fake.states["climate.apartament1"]["state"] == "heat" and fake.states["climate.apartament1"]["attributes"]["temperature"] == 23
    assert (await (await guest.get(api)).json())["mode"] == "manual"

    # Away until tomorrow: heat at the away temperature, back to the program when the time has come.
    portal._last_change.clear()
    until = (datetime.now(portal.tz) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    r = await guest.post(api + "/action", json={"action": "mode", "mode": "away", "temperature": 15, "until": until})
    snap = (await r.json())["apartment"]
    await asyncio.sleep(0.1)
    assert snap["mode"] == "away" and snap["away_temp"] == 15 and snap["away_until"].startswith(until)
    assert fake.states["climate.apartament1"]["state"] == "heat" and fake.states["climate.apartament1"]["attributes"]["temperature"] == 15
    await portal.apartments_tick(datetime.now(portal.tz) + timedelta(days=2))
    await asyncio.sleep(0.1)
    assert fake.states["climate.apartament1"]["state"] == "auto" and portal.apartments.get(apt_id)["away_until"] is None
    portal.apartments.update(apt_id, intent_at=0)  # past the grace time: the mode comes from the thermostat
    assert (await (await guest.get(api)).json())["mode"] == "program"

    # The weekly program is written to the thermostat (dp 37).
    portal._last_change.clear()
    prog = [list(map(list, d)) for d in DEFAULT_PROGRAM]
    prog[6][3] = ["22:30", 18.5]
    r = await guest.post(api + "/action", json={"action": "program", "program": prog})
    assert r.status == 200
    dev, dp, value = fake.tuya_dps[-1]
    assert (dev, dp) == ("bf5ba24a5d28f053ef7wnh", 37) and decode_program(value)[6][3] == ["22:30", 18.5]
    assert (await r.json())["apartment"]["program_at"]

    # Child lock (dp 40) and off.
    portal._last_change.clear()
    await guest.post(api + "/action", json={"action": "child_lock", "value": True})
    assert fake.tuya_dps[-1][1:] == (40, True)
    portal._last_change.clear()
    await guest.post(api + "/action", json={"action": "mode", "mode": "off"})
    await asyncio.sleep(0.1)
    assert fake.states["climate.apartament1"]["state"] == "off"

    # Frost guard: off and colder than the frost point -> heat at the frost point, then off again once warm.
    attrs = dict(fake.states["climate.apartament1"]["attributes"], current_temperature=6.2)
    await fake.set_state("climate.apartament1", "off", attrs)
    await asyncio.sleep(0.1)
    await portal.apartments_tick()
    await asyncio.sleep(0.1)
    st = fake.states["climate.apartament1"]
    assert st["state"] == "heat" and st["attributes"]["temperature"] == 7.0 and portal.apartments.get(apt_id)["guard"]
    assert fake.notifications and "îngheț" in fake.notifications[-1]["title"]
    await fake.set_state("climate.apartament1", "heat", dict(st["attributes"], current_temperature=9.5))
    await asyncio.sleep(0.1)
    await portal.apartments_tick()
    await asyncio.sleep(0.1)
    assert fake.states["climate.apartament1"]["state"] == "off" and not portal.apartments.get(apt_id)["guard"]

    # Admin: the frost point is written to the thermostat (dp 26 x10, dp 10 on) and lifts the program under it.
    r = await admin.post(f"/api/apartments/{apt_id}/settings", json={"frost_temp": 10})
    row = await r.json()
    assert row["frost_temp"] == 10 and (("bf5ba24a5d28f053ef7wnh", 26, 100) in fake.tuya_dps) and (("bf5ba24a5d28f053ef7wnh", 10, True) in fake.tuya_dps)
    r = await admin.post(f"/api/apartments/{apt_id}/settings", json={"frost_temp": 15})
    row = await r.json()
    assert min(t for day in row["program"] for _, t in day) == 18.5  # nothing under 15
    portal.apartments.update(apt_id, program=[[[h, 12.0] for h, _ in day] for day in row["program"]])
    row = await (await admin.post(f"/api/apartments/{apt_id}/settings", json={"frost_temp": 14})).json()
    assert {t for day in row["program"] for _, t in day} == {14.0} and decode_program(fake.tuya_dps[-1][2])[0][0][1] == 14.0
    await admin.post(f"/api/apartments/{apt_id}/settings", json={"frost_temp": 7})
    assert (await admin.post(f"/api/apartments/{apt_id}/settings", json={"frost_temp": 20})).status == 400

    # Gas: shown to the residents only when enabled.
    await admin.post(f"/api/apartments/{apt_id}/settings", json={"gas_today": "sensor.ap1_gas_today"})
    assert (await (await guest.get(api)).json())["gas"] is None
    await admin.post(f"/api/apartments/{apt_id}/settings", json={"gas_enabled": True})
    assert (await (await guest.get(api)).json())["gas"]["today"] == {"value": 1.25, "unit": "m³"}
    row = await (await admin.post(f"/api/apartments/{apt_id}/settings", json={"cost_month": "sensor.facturare_apartament1_cost_luna"})).json()
    assert row["cost_month"] == "sensor.facturare_apartament1_cost_luna"
    gas = (await (await guest.get(api)).json())["gas"]
    assert gas["cost_month"] == {"value": 123.46, "unit": "RON"} and gas["cost_today"] is None

    # Access: view only, then suspended.
    await admin.post(f"/api/apartments/{apt_id}/settings", json={"access": "view"})
    assert (await guest.post(api + "/action", json={"action": "mode", "mode": "program"})).status == 403
    assert (await (await guest.get(api)).json())["view_only"] is True
    await admin.post(f"/api/apartments/{apt_id}/settings", json={"access": "off"})
    r = await guest.get(api)
    assert r.status == 403 and (await r.json())["error"] == "suspended"
    await admin.post(f"/api/apartments/{apt_id}/settings", json={"access": "on"})

    # Admin changes the PIN: the old session must enter the new one; a new code replaces the old one.
    await admin.post(f"/api/apartments/{apt_id}/pin", json={"pin": "4321"})
    assert (await guest.get(api)).status == 401
    assert (await admin.post(f"/api/apartments/{apt_id}/pin", json={"pin": "12"})).status == 400
    row = await (await admin.post(f"/api/apartments/{apt_id}/code", json={})).json()
    assert (await guest.get(api)).status == 404 and portal.apt_tokens.token_for(apt_id) != tok
    r = await admin.post(f"/api/apartments/{apt_id}/code", json={"code": "ap1-vox"})
    assert r.status == 200 and portal.apt_for_token("ap1-vox") == apt_id

    # Admin controls the thermostat like the residents, and sees everything in the list.
    r = await admin.post(f"/api/apartments/{apt_id}/action", json={"action": "mode", "mode": "comfort"})
    await asyncio.sleep(0.1)
    assert (await r.json())["mode"] == "comfort" and fake.states["climate.apartament1"]["attributes"]["temperature"] == 22
    lst = await (await admin.get("/api/apartments")).json()
    assert [a["id"] for a in lst["apartments"]] == [apt_id] and any(c["entity_id"] == "climate.apartament1" for c in lst["climates"])
    assert any(a["action"] == "apartment_program" for a in portal.audit.tail(50, "ap:" + apt_id))
    assert (await admin.get("/print-ap")).status == 200 and (await admin.get(f"/qr/ap/{apt_id}.svg")).status == 200

    await admin.post(f"/api/apartments/{apt_id}/delete", json={})
    assert portal.apartments.get(apt_id) is None and (await guest.get("/camera/ap/api/ap1-vox")).status == 404


async def test_apartment_needs_a_thermostat(env):
    _, _, _, admin = env
    r = await admin.post("/api/apartments", json={"name": "Ap 3", "climate": ""})
    assert r.status == 400
    r = await admin.post("/api/apartments", json={"name": "", "climate": "climate.x"})
    assert r.status == 400


def test_no_onedrive_conflict_copies_in_the_addon():
    # OneDrive renames a folder to "name 2" on a sync conflict; 0.32.1 shipped without static/apartment because of it.
    import re
    from pathlib import Path
    app = Path(__file__).resolve().parents[1] / "room_climate_portal" / "app"
    copies = [str(p.relative_to(app)) for p in app.rglob("*") if re.search(r" \d+(\.\w+)?$", p.name)]
    assert copies == []
    assert (app / "portal" / "static" / "apartment" / "index.html").exists()


def test_history_series_from_recorder_rows():
    from portal.apartments import history_series, thin
    h = 3600
    rows = [
        {"s": "heat", "a": {"current_temperature": 20.0, "temperature": 22.0, "hvac_action": "heating"}, "lc": 1000.0},
        {"s": "heat", "a": {"current_temperature": 21.0, "temperature": 22.0, "hvac_action": "heating"}, "lc": 1000.0, "lu": 1000.0 + h},
        {"s": "heat", "a": {"current_temperature": 22.0, "temperature": 22.0, "hvac_action": "idle"}, "lc": 1000.0 + 2 * h},
        {"s": "off", "a": {"current_temperature": 21.5, "temperature": 22.0, "hvac_action": "idle"}, "lc": 1000.0 + 3 * h},
        {"s": "unavailable", "lc": 1000.0 + 4 * h},
    ]
    out = history_series(rows, 1000_000, (1000 + 5 * h) * 1000)
    assert out["cur"] == [[1000_000, 20.0], [(1000 + h) * 1000, 21.0], [(1000 + 2 * h) * 1000, 22.0], [(1000 + 3 * h) * 1000, 21.5]]
    assert out["target"] == [[1000_000, 22.0], [(1000 + 3 * h) * 1000, None]]  # off: no target
    assert out["heating"] == [[1000_000, (1000 + 2 * h) * 1000]] and out["first"] == 1000_000
    pts = [[i * 1000, 20 + (i % 7) / 10] for i in range(10000)]
    thinned = thin(pts, 0, 10_000_000, 1500)
    assert len(thinned) <= 1500 and min(p[1] for p in thinned) == 20.0 and max(p[1] for p in thinned) == 20.6
    assert [p[0] for p in thinned] == sorted(p[0] for p in thinned)


async def test_apartment_history_for_resident_and_admin(env):
    fake, portal, guest, admin = env
    await add_thermostat(fake)
    apt_id = await portal.apt_create("Garsoniera1", "climate.apartament1")
    portal.apt_set_pin(apt_id, None)
    t = datetime.now(portal.tz).timestamp() - 7200
    fake.history["climate.apartament1"] = [
        {"s": "heat", "a": {"current_temperature": 20.5, "temperature": 22.0, "hvac_action": "heating"}, "lc": t},
        {"s": "heat", "a": {"current_temperature": 22.0, "temperature": 22.0, "hvac_action": "idle"}, "lc": t + 3600},
    ]
    tok = portal.apt_tokens.token_for(apt_id)
    r = await guest.get(f"/camera/ap/api/{tok}/history")
    assert r.status == 200
    data = await r.json()
    assert [p[1] for p in data["cur"]] == [20.5, 22.0] and len(data["heating"]) == 1
    q = fake.history_calls[-1]
    assert q["entity_ids"] == ["climate.apartament1"] and q["no_attributes"] is False
    # A month back, from the admin page; a reversed period is refused.
    end = datetime.now(portal.tz)
    r = await admin.get(f"/api/apartments/{apt_id}/history", params={"start": (end - timedelta(days=30)).isoformat(), "end": end.isoformat()})
    assert r.status == 200
    r = await admin.get(f"/api/apartments/{apt_id}/history", params={"start": end.isoformat(), "end": (end - timedelta(days=1)).isoformat()})
    assert r.status == 400
    assert (await admin.get("/static/history.js")).status == 200


async def test_residents_browse_earlier_months(env, monkeypatch):
    fake, portal, guest, admin = env
    await add_thermostat(fake)
    apt_id = await portal.apt_create("Garsoniera1", "climate.apartament1")
    portal.apt_set_pin(apt_id, None)
    api = f"/camera/ap/api/{portal.apt_tokens.token_for(apt_id)}"
    from portal.billing import GAS_ENTITY, UNITS, build_report

    current = datetime.now(portal.tz).strftime("%Y-%m")
    asked = []

    async def report(month=None):
        asked.append(month)
        daily = {GAS_ENTITY: {f"{month}-01": 100.0}, UNITS[3]["heat"]: {f"{month}-01": 30.0}, UNITS[4]["heat"]: {f"{month}-01": 10.0}}
        return build_report(month, daily, {"number.apartamente_ariston_gas_cost": {"state": "0.5"}}, ["2026-12"], current)

    monkeypatch.setattr(portal, "billing_report", report)
    assert (await guest.get(api + "/billing")).status == 403              # gas hidden from the residents
    await admin.post(f"/api/apartments/{apt_id}/settings", json={"gas_enabled": True})
    assert (await guest.get(api + "/billing")).status == 400              # no sensor.facturare_* picked yet
    assert (await (await guest.get(api)).json())["gas"]["months"] is False
    await admin.post(f"/api/apartments/{apt_id}/settings", json={"cost_month": "sensor.facturare_garsoniera1_cost_luna"})
    assert (await (await guest.get(api)).json())["gas"]["months"] is True

    r = await guest.get(api + "/billing", params={"month": "2026-12"})
    d = await r.json()
    assert r.status == 200 and d["unit"] == "204" and d["month"] == "2026-12" and d["current"] == current
    assert d["gas_kwh"] == 75.0 and d["cost"] == 37.5 and d["months"][0] == current and "2026-12" in d["months"]
    assert d["days"] == [{"day": "2026-12-01", "gas_kwh": 75.0, "cost": 37.5, "estimated": False}]
    assert "units" not in d                                                # only this apartment's figures
    await guest.get(api + "/billing", params={"month": "2026-12"})
    assert asked.count("2026-12") == 1                                     # cached
    assert (await guest.get(api + "/billing")).status == 200 and asked[-1] == current
    assert (await guest.get(api + "/billing", params={"month": "2099-01"})).status == 400
    assert (await guest.get(api + "/billing", params={"month": "12-2026"})).status == 400
