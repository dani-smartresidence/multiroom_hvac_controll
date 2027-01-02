"""End to end: the portal against the fake HA, through the real HTTP apps."""
import asyncio
import json
import time
from datetime import datetime, timedelta

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from fake_ha import TOKEN, FakeHA
from portal.config import HAConnection, Options, Paths
from portal.core import Portal
from portal.ha import HAClient
from portal.web import build_admin_app, build_guest_app


@pytest.fixture
async def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTAL_ADMIN_OPEN", "1")
    fake = FakeHA()
    ha_server = TestServer(fake.app())
    await ha_server.start_server()
    base = str(ha_server.make_url("")).rstrip("/")
    session = aiohttp.ClientSession()
    conn = HAConnection(base.replace("http", "ws") + "/api/websocket", base + "/api", TOKEN)
    ha = HAClient(conn, session)
    opts = Options(public_url="https://climate.example.ro", outdoor_sensor="sensor.outdoor_temperature")
    portal = Portal(opts, Paths(data=tmp_path / "data", config=tmp_path / "cfg"), ha)
    task = asyncio.create_task(ha.run_forever())
    for _ in range(100):
        if portal.ready and portal.schedules:
            break
        await asyncio.sleep(0.05)
    await asyncio.sleep(0.2)
    guest = TestClient(TestServer(build_guest_app(portal)))
    admin = TestClient(TestServer(build_admin_app(portal)))
    await guest.start_server()
    await admin.start_server()
    yield fake, portal, guest, admin
    await guest.close()
    await admin.close()
    await ha.stop()
    task.cancel()
    await session.close()
    await ha_server.close()


async def test_room_snapshot(env):
    fake, portal, guest, _ = env
    tok = portal.tokens.token_for("camera_204")
    r = await guest.get(f"/camera/api/{tok}")
    assert r.status == 200
    data = await r.json()
    assert data["name"] == "Camera 204"
    assert data["climate"]["current"] == 21.4 and data["climate"]["target"] == 22.5
    assert data["climate"]["min"] == 16 and data["climate"]["max"] == 25
    assert data["humidity"] == 44 and data["outdoor"] == 6
    assert data["lead_minutes"] == 120  # default for all rooms
    first = data["events"][0]
    assert first["summary"] == "Ședința consiliului" and first["lead_minutes"] == 120
    assert data["events"][1]["lead_minutes"] == 120  # "precondition: 30" in the event is ignored
    assert r.headers["Content-Security-Policy"].startswith("default-src 'self'")
    assert r.headers["Referrer-Policy"] == "no-referrer"


async def test_invalid_token_and_page(env):
    _, portal, guest, _ = env
    r = await guest.get("/camera/api/AAAAAAAAAAAAAAAAAAAAAA")
    assert r.status == 404
    assert (await r.json())["error"] == "invalid_code"
    page = await guest.get("/camera/AAAAAAAAAAAAAAAAAAAAAA")
    text = await page.text()
    assert page.status == 200 and 'data-default-lang="ro"' in text and 'data-base="/camera"' in text
    assert 'src="/camera/static/app.js?v=' in text
    assert (await guest.get("/camera/static/app.js")).status == 200


async def test_setpoint_clamped_and_rate_limited(env):
    fake, portal, guest, _ = env
    tok = portal.tokens.token_for("camera_204")
    r = await guest.post(f"/camera/api/{tok}/setpoint", json={"name": "Ana", "temperature": 30})
    assert r.status == 200 and (await r.json())["temperature"] == 25
    call = [c for c in fake.service_calls if c["service"] == "set_temperature"][-1]
    assert call["target"]["entity_id"] == "climate.camera_204" and call["service_data"]["temperature"] == 25
    r = await guest.post(f"/camera/api/{tok}/setpoint", json={"name": "Ana", "temperature": 22})
    assert r.status == 429
    await asyncio.sleep(0.1)
    assert portal.states["climate.camera_204"]["attributes"]["temperature"] == 25
    assert portal.audit.tail(5)[0]["new"] == 25


async def test_mode_change_blocked_by_default(env):
    _, portal, guest, _ = env
    tok = portal.tokens.token_for("camera_204")
    r = await guest.post(f"/camera/api/{tok}/mode", json={"name": "Ana", "hvac_mode": "off"})
    assert r.status == 403


async def test_stream_pushes_updates(env):
    fake, portal, guest, _ = env
    tok = portal.tokens.token_for("camera_204")
    resp = await guest.get(f"/camera/api/{tok}/stream")
    line = await resp.content.readline()
    assert json.loads(line[6:])["room"]["climate"]["current"] == 21.4
    await resp.content.readline()
    attrs = dict(fake.states["climate.camera_204"]["attributes"], current_temperature=21.9)
    await fake.set_state("climate.camera_204", "heat", attrs)
    line = await asyncio.wait_for(resp.content.readline(), 5)
    assert json.loads(line[6:])["room"]["climate"]["current"] == 21.9
    resp.close()


async def test_precondition_sensor_published(env):
    fake, portal, _, _ = env
    pub = fake.published["sensor.camera_204_next_precondition"]
    ev = portal.schedules["camera_204"][0]
    assert pub["state"] == ev["precondition_start"]
    assert pub["attributes"]["device_class"] == "timestamp"
    assert pub["attributes"]["target_temperature"] == 22
    assert pub["attributes"]["climate_entity"] == "climate.camera_204"


async def test_admin_rotate_invalidates_old_code(env):
    _, portal, guest, admin = env
    old = portal.tokens.token_for("camera_101")
    rooms = await (await admin.get("/api/rooms")).json()
    assert {r["id"] for r in rooms} == {"camera_101", "camera_102", "camera_204"}
    r = await admin.post("/api/rooms/camera_101/rotate")
    new_url = (await r.json())["url"]
    assert old not in new_url and "/camera/" in new_url
    assert (await guest.get(f"/camera/api/{old}")).status == 404
    assert (await guest.get("/camera/api/" + new_url.rsplit("/", 1)[1])).status == 200
    svg = await admin.get("/qr/camera_101.svg")
    assert svg.status == 200 and "<svg" in await svg.text()
    sheet = await (await admin.get("/print")).text()
    assert sheet.count('class="card"') == 3


async def test_admin_room_rows_carry_panel_fields(env):
    _, portal, _, admin = env
    rooms = {r["id"]: r for r in await (await admin.get("/api/rooms")).json()}
    r = rooms["camera_204"]
    assert r["next_event"] is not None and r["events"][0] == r["next_event"]
    assert all(not e["all_day"] for e in r["events"]) and len(r["events"]) <= 5
    assert "precondition_start" in r["events"][0]
    for room in rooms.values():
        assert {"circuit_on", "category", "boiler_name"} <= room.keys()
        assert isinstance(room["circuit_on"], bool)


async def test_pin_flow(env):
    _, portal, guest, admin = env
    tok = portal.tokens.token_for("camera_204")
    r = await admin.post("/api/rooms/camera_204/pin", json={"pin": "12x4"})
    assert r.status == 400
    r = await admin.post("/api/rooms/camera_204/pin", json={"pin": "4821"})
    assert r.status == 200 and (await r.json())["pin_enabled"] is True

    r = await guest.get(f"/camera/api/{tok}")
    assert r.status == 401
    body = await r.json()
    assert body["error"] == "pin_required" and body["name"] == "Camera 204"
    assert (await guest.post(f"/camera/api/{tok}/setpoint", json={"name": "Ana", "temperature": 22})).status == 401
    assert (await guest.get(f"/camera/api/{tok}/stream")).status == 401

    r = await guest.post(f"/camera/api/{tok}/pin", json={"name": "Ana", "pin": "0000"})
    assert r.status == 403 and (await r.json())["attempts_left"] == 4
    r = await guest.post(f"/camera/api/{tok}/pin", json={"name": "Ana", "pin": "4821"})
    assert r.status == 200
    cookie = r.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "Path=/camera/" in cookie and "SameSite=Strict" in cookie
    assert (await guest.get(f"/camera/api/{tok}")).status == 200

    # Other rooms are unaffected; changing the PIN logs the phone out.
    assert (await guest.get(f"/camera/api/{portal.tokens.token_for('camera_101')}")).status == 200
    await admin.post("/api/rooms/camera_204/pin", json={"pin": "9999"})
    assert (await guest.get(f"/camera/api/{tok}")).status == 401
    await admin.post("/api/pin_all", json={"pin": None})
    assert (await guest.get(f"/camera/api/{tok}")).status == 200


async def test_pin_lockout(env):
    _, portal, guest, admin = env
    tok = portal.tokens.token_for("camera_101")
    await admin.post("/api/rooms/camera_101/pin", json={"pin": "123456"})
    for _ in range(4):
        assert (await guest.post(f"/camera/api/{tok}/pin", json={"name": "Ana", "pin": "000000"})).status == 403
    r = await guest.post(f"/camera/api/{tok}/pin", json={"name": "Ana", "pin": "000000"})
    assert r.status == 429
    r = await guest.post(f"/camera/api/{tok}/pin", json={"name": "Ana", "pin": "123456"})
    assert r.status == 429 and (await r.json())["retry_after"] > 0


async def test_admin_custom_code(env):
    _, portal, guest, admin = env
    old = portal.tokens.token_for("camera_204")
    r = await admin.post("/api/rooms/camera_204/code", json={"code": "c204"})
    row = await r.json()
    assert r.status == 200 and row["custom_code"] and row["url"].endswith("/camera/c204")
    assert (await guest.get(f"/camera/api/{old}")).status == 404
    assert (await guest.get("/camera/api/c204")).status == 200
    assert (await guest.get("/camera/c204")).status == 200
    r = await admin.post("/api/rooms/camera_101/code", json={"code": "C204"})
    assert r.status == 400 and "folosește deja" in (await r.json())["error"]
    r = await admin.post("/api/rooms/camera_204/code", json={"code": None})
    assert not (await r.json())["custom_code"]
    assert (await guest.get("/camera/api/c204")).status == 404


async def test_assets_are_versioned(env):
    _, _, guest, admin = env
    html = await (await admin.get("/")).text()
    assert "static/admin.js?v=" in html and "__V__" not in html
    # live.js defines Live, which admin.js and plant.js use as they load
    assert html.index("static/live.js?v=") < html.index("static/admin.js?v=") < html.index("static/plant.js?v=")
    for asset in ("admin.js", "live.js"):
        r = await admin.get("/static/" + asset)
        assert r.status == 200 and r.headers["Cache-Control"] == "no-cache"
    page = await (await guest.get("/camera/AAAAAAAAAAAAAAAAAAAAAA")).text()
    assert "/camera/static/app.js?v=" in page
    assert (await guest.get("/camera/static/app.js")).headers["Cache-Control"] == "no-cache"


def _set_end(portal, room_id, minutes_from_now):
    from datetime import datetime, timedelta
    h = portal.holds.active(room_id)
    h["end"] = (datetime.now(portal.tz) + timedelta(minutes=minutes_from_now)).isoformat()


async def test_setpoint_starts_manual_heating_that_turns_off(env):
    from datetime import datetime
    fake, portal, guest, _ = env
    await fake.set_state("climate.camera_102", "off", fake.states["climate.camera_102"]["attributes"])
    await asyncio.sleep(0.1)
    tok = portal.tokens.token_for("camera_102")
    r = await guest.post(f"/camera/api/{tok}/setpoint", json={"name": "Ana", "temperature": 22})
    assert r.status == 200
    call = [c for c in fake.service_calls if c["service"] == "set_temperature"][-1]
    assert call["service_data"] == {"temperature": 22, "hvac_mode": "heat"}  # switched on from off
    hold = portal.holds.active("camera_102")
    left = datetime.fromisoformat(hold["end"]) - datetime.now(portal.tz)
    assert 119 * 60 < left.total_seconds() <= 120 * 60
    data = await (await guest.get(f"/camera/api/{tok}")).json()
    assert data["holds"][0]["active"] and data["hold_default_minutes"] == 120

    _set_end(portal, "camera_102", -1)
    await portal.process_holds()
    await asyncio.sleep(0.1)
    assert portal.holds.active("camera_102") is None
    assert fake.states["climate.camera_102"]["state"] == "off"


async def test_hold_actions(env):
    from datetime import datetime, timedelta
    fake, portal, guest, _ = env
    tok = portal.tokens.token_for("camera_102")
    url = f"/camera/api/{tok}/hold"
    r = await guest.post(url, json={"name": "Ana", "action": "start", "minutes": 60, "temperature": 23})
    assert r.status == 200
    room = (await r.json())["room"]
    h = room["holds"][0]
    assert h["target"] == 23 and h["kind"] == "manual"
    end1 = datetime.fromisoformat(h["end"])
    r = await guest.post(url, json={"name": "Ana", "action": "extend", "minutes": 30})
    end2 = datetime.fromisoformat((await r.json())["room"]["holds"][0]["end"])
    assert end2 - end1 == timedelta(minutes=30)
    target = (datetime.now(portal.tz) + timedelta(hours=3)).strftime("%H:%M")
    r = await guest.post(url, json={"name": "Ana", "action": "until", "until": target})
    assert (await r.json())["room"]["holds"][0]["end"][11:16] == target
    r = await guest.post(url, json={"name": "Ana", "action": "extend", "minutes": 60 * 20})
    assert r.status == 400 and (await r.json())["error"] == "too_long"
    r = await guest.post(url, json={"name": "Ana", "action": "bogus"})
    assert r.status == 400

    await asyncio.sleep(3.1)  # rate limit between thermostat changes
    r = await guest.post(url, json={"name": "Ana", "action": "stop"})
    assert r.status == 200 and (await r.json())["room"]["holds"] == []
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_102"]["state"] == "off"

    start = (datetime.now(portal.tz) + timedelta(hours=1)).strftime("%H:%M")
    end = (datetime.now(portal.tz) + timedelta(hours=2)).strftime("%H:%M")
    r = await guest.post(url, json={"name": "Ana", "action": "plan", "start": start, "until": end, "temperature": 21.5})
    assert r.status == 200
    planned = (await r.json())["room"]["holds"][0]
    assert not planned["active"] and planned["kind"] == "planned"
    r = await guest.post(url, json={"name": "Ana", "action": "plan", "start": start, "until": end})
    assert (await r.json())["error"] == "overlap"

    # The planned period starts: heating turns on at its temperature.
    portal.holds.holds[0]["start"] = (datetime.now(portal.tz) - timedelta(seconds=5)).isoformat()
    await portal.process_holds()
    await asyncio.sleep(0.1)
    assert portal.holds.active("camera_102")["id"] == planned["id"]
    st = fake.states["climate.camera_102"]
    assert st["state"] == "heat" and st["attributes"]["temperature"] == 21.5

    r = await guest.post(url, json={"name": "Ana", "action": "plan", "start": start, "until": end})
    pid = [h for h in (await r.json())["room"]["holds"] if not h["active"]][0]["id"]
    r = await guest.post(url, json={"name": "Ana", "action": "cancel", "id": pid})
    assert [h["id"] for h in (await r.json())["room"]["holds"]] == [planned["id"]]


async def test_hold_end_keeps_heating_during_event(env):
    fake, portal, guest, _ = env
    # camera_204 is preconditioning for an event that starts in 29 min (lead 120 min).
    tok = portal.tokens.token_for("camera_204")
    r = await guest.post(f"/camera/api/{tok}/hold", json={"name": "Ana", "action": "start", "minutes": 30})
    assert r.status == 200
    _set_end(portal, "camera_204", -1)
    await portal.process_holds()
    await asyncio.sleep(0.1)
    assert portal.holds.active("camera_204") is None
    assert fake.states["climate.camera_204"]["state"] == "heat"
    assert not [c for c in fake.service_calls if c["service"] == "set_hvac_mode"]


async def test_hold_needs_pin(env):
    _, portal, guest, admin = env
    rid = "camera_102"
    r = await admin.post(f"/api/rooms/{rid}/pin", json={"pin": "4321"})
    assert r.status == 200
    tok = portal.tokens.token_for(rid)
    r = await guest.post(f"/camera/api/{tok}/hold", json={"name": "Ana", "action": "start"})
    assert r.status == 401


async def test_admin_rooms_show_hold(env):
    _, portal, guest, admin = env
    tok = portal.tokens.token_for("camera_102")
    await guest.post(f"/camera/api/{tok}/hold", json={"name": "Ana", "action": "start", "minutes": 60})
    rows = {r["id"]: r for r in await (await admin.get("/api/rooms")).json()}
    assert rows["camera_102"]["hold"]["active"] and rows["camera_102"]["planned"] == 0
    assert rows["camera_204"]["hold"] is None


async def test_admin_sets_temperature_and_mode(env):
    fake, portal, guest, admin = env
    r = await admin.post("/api/rooms/camera_204/temperature", json={"temperature": 30})
    assert r.status == 200 and (await r.json())["target"] == 25  # clamped to the room max
    # No rate limit for staff, and no auto-off timer.
    r = await admin.post("/api/rooms/camera_204/temperature", json={"temperature": 21.3})
    assert r.status == 200 and (await r.json())["target"] == 21.3  # staff are not tied to the guests' step
    r = await admin.post("/api/rooms/camera_204/temperature", json={"temperature": 21})
    assert r.status == 200 and (await r.json())["target"] == 21
    assert portal.holds.active("camera_204") is None
    r = await admin.post("/api/rooms/camera_204/mode", json={"hvac_mode": "off"})
    row = await r.json()
    assert r.status == 200 and row["hvac_mode"] == "off" and row["hvac_modes"] == ["off", "heat"]
    assert fake.states["climate.camera_204"]["state"] == "off"
    r = await admin.post("/api/rooms/camera_204/mode", json={"hvac_mode": "cool"})
    assert r.status == 400
    r = await admin.post("/api/rooms/camera_204/temperature", json={"temperature": "x"})
    assert r.status == 400
    # Guests still cannot change the mode.
    tok = portal.tokens.token_for("camera_204")
    assert (await guest.post(f"/camera/api/{tok}/mode", json={"name": "Ana", "hvac_mode": "heat"})).status == 403


async def test_timer_end_restores_admin_settings(env):
    fake, portal, guest, admin = env
    await admin.post("/api/rooms/camera_102/temperature", json={"temperature": 19})
    row = await (await admin.post("/api/rooms/camera_102/mode", json={"hvac_mode": "heat"})).json()
    assert row["default"] == {"hvac_mode": "heat", "temperature": 19}
    tok = portal.tokens.token_for("camera_102")
    await guest.post(f"/camera/api/{tok}/hold", json={"name": "Ana", "action": "start", "minutes": 60, "temperature": 23})
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_102"]["attributes"]["temperature"] == 23
    _set_end(portal, "camera_102", -1)
    await portal.process_holds()
    await asyncio.sleep(0.1)
    st = fake.states["climate.camera_102"]
    assert st["state"] == "heat" and st["attributes"]["temperature"] == 19
    assert portal.audit.tail(1)[0]["action"] == "restore_default"


async def test_event_end_restores_admin_settings(env):
    from datetime import datetime, timedelta
    fake, portal, _, admin = env
    await admin.post("/api/rooms/camera_204/temperature", json={"temperature": 18})
    await admin.post("/api/rooms/camera_204/mode", json={"hvac_mode": "off"})
    await fake.set_state("climate.camera_204", "heat", fake.states["climate.camera_204"]["attributes"])  # event heating
    await asyncio.sleep(0.1)
    now = datetime.now(portal.tz)
    await portal.process_holds()  # the first event is preconditioning now: it is tracked
    assert portal.schedules["camera_204"][0]["summary"] in [k[2] for k in portal._running_events]
    assert fake.states["climate.camera_204"]["state"] == "heat"  # nothing changes while it runs
    ev = portal.schedules["camera_204"][0]
    ev["end"] = (now - timedelta(seconds=1)).isoformat()
    await portal.process_holds()
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_204"]["state"] == "off"
    assert not portal._running_events


async def test_admin_preset_and_restore(env):
    fake, portal, guest, admin = env
    rows = {r["id"]: r for r in await (await admin.get("/api/rooms")).json()}
    assert rows["camera_101"]["preset_modes"] == ["none", "home", "away", "eco", "comfort"]
    assert rows["camera_204"]["preset_modes"] == []
    r = await admin.post("/api/rooms/camera_101/preset", json={"preset_mode": "away"})
    row = await r.json()
    assert r.status == 200 and row["preset_mode"] == "away"
    assert row["default"]["preset_mode"] == "away" and row["default"]["hvac_mode"] == "heat"
    assert (await admin.post("/api/rooms/camera_101/preset", json={"preset_mode": "party"})).status == 400
    # Manual heating, then the timer ends: back to the away preset (room settings mode).
    portal.options.manual_end = "room_settings"
    tok = portal.tokens.token_for("camera_101")
    await guest.post(f"/camera/api/{tok}/hold", json={"name": "Ana", "action": "start", "minutes": 60, "temperature": 23})
    await asyncio.sleep(0.1)
    await fake.set_state("climate.camera_101_trv", "heat", dict(fake.states["climate.camera_101_trv"]["attributes"], preset_mode="none"))
    await asyncio.sleep(0.1)
    _set_end(portal, "camera_101", -1)
    await portal.process_holds()
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_101_trv"]["attributes"]["preset_mode"] == "away"
    assert portal.audit.tail(1)[0]["preset"] == "away"
    # A temperature set on the admin page is kept with the preset.
    row = await (await admin.post("/api/rooms/camera_101/temperature", json={"temperature": 20})).json()
    assert row["default"]["preset_mode"] == "away" and row["default"]["temperature"] == 20


async def test_restore_keeps_admin_temperature_over_preset(env):
    """The away preset brings 16 °C on the thermostat; the room's saved temperature must win (D01: 14 instead of 16)."""
    fake, portal, guest, admin = env
    await admin.post("/api/rooms/camera_101/temperature", json={"temperature": 18.4})
    row = await (await admin.post("/api/rooms/camera_101/preset", json={"preset_mode": "away"})).json()
    assert row["default"]["temperature"] == 18.4 and row["default"]["preset_mode"] == "away"
    await asyncio.sleep(0.1)
    attrs = fake.states["climate.camera_101_trv"]["attributes"]
    assert attrs["preset_mode"] == "away" and attrs["temperature"] == 18.4
    portal.options.manual_end = "room_settings"
    tok = portal.tokens.token_for("camera_101")
    await guest.post(f"/camera/api/{tok}/hold", json={"name": "Ana", "action": "start", "minutes": 60, "temperature": 23})
    _set_end(portal, "camera_101", -1)
    await portal.process_holds()
    await asyncio.sleep(0.1)
    attrs = fake.states["climate.camera_101_trv"]["attributes"]
    assert attrs["preset_mode"] == "away" and attrs["temperature"] == 18.4
    assert portal.audit.tail(1)[0]["new"] == 18.4


async def test_admin_manual_heating(env):
    from datetime import datetime
    fake, portal, guest, admin = env
    await admin.post("/api/rooms/camera_102/temperature", json={"temperature": 18})
    url = "/api/rooms/camera_102/hold"
    r = await admin.post(url, json={"action": "start", "minutes": 60, "temperature": 21.3})
    row = await r.json()
    assert r.status == 200 and row["hold"]["active"] and row["hold"]["target"] == 21.3
    assert row["hold_default_minutes"] == 120 and row["holds"][0]["active"]
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_102"]["attributes"]["temperature"] == 21.3
    end = datetime.fromisoformat(row["hold"]["end"])
    # No rate limit for staff: extend and change the temperature right away.
    row = await (await admin.post(url, json={"action": "extend", "minutes": 30})).json()
    assert (datetime.fromisoformat(row["hold"]["end"]) - end).total_seconds() == 30 * 60
    row = await (await admin.post(url, json={"action": "target", "temperature": 22.4})).json()
    assert row["hold"]["target"] == 22.4 and row["hold"]["end"] == portal.holds.active("camera_102")["end"]
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_102"]["attributes"]["temperature"] == 22.4
    # While it runs, the room settings are only saved, for when it ends.
    row = await (await admin.post("/api/rooms/camera_102/temperature", json={"temperature": 17.5})).json()
    assert row["default"]["temperature"] == 17.5
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_102"]["attributes"]["temperature"] == 22.4
    # Guests cannot use the admin-only action.
    tok = portal.tokens.token_for("camera_102")
    assert (await guest.post(f"/camera/api/{tok}/hold", json={"name": "Ana", "action": "target", "temperature": 25})).status == 400
    r = await admin.post(url, json={"action": "until", "until": "99:00"})
    assert r.status == 400 and "oră" in (await r.json())["error"]
    row = await (await admin.post(url, json={"action": "stop"})).json()
    assert row["hold"] is None
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_102"]["attributes"]["temperature"] == 17.5
    # A planned period, then removed.
    row = await (await admin.post(url, json={"action": "plan", "start": "23:00", "until": "23:45", "temperature": 20.2})).json()
    planned = [h for h in row["holds"] if not h["active"]]
    assert len(planned) == 1 and planned[0]["target"] == 20.2 and row["planned"] == 1
    row = await (await admin.post(url, json={"action": "cancel", "id": planned[0]["id"]})).json()
    assert row["holds"] == []
    actions = [a["action"] for a in portal.audit.tail(20)]
    assert "heating_target" in actions and "default_temperature" in actions


async def test_guest_presets_and_no_off(env):
    fake, portal, guest, admin = env
    tok = portal.tokens.token_for("camera_101")
    data = await (await guest.get(f"/camera/api/{tok}")).json()
    assert [p["key"] for p in data["guest_presets"]] == ["heat", "eco"]
    assert (await (await guest.get(f"/camera/api/{portal.tokens.token_for('camera_204')}")).json())["guest_presets"] == []
    # Thermostat off (set by the admin): Încălzire turns heating on with the home preset and starts manual heating.
    await admin.post("/api/rooms/camera_101/mode", json={"hvac_mode": "off"})
    r = await guest.post(f"/camera/api/{tok}/preset", json={"name": "Ana", "preset": "heat"})
    assert r.status == 200
    await asyncio.sleep(0.1)
    st = fake.states["climate.camera_101_trv"]
    assert st["state"] == "heat" and st["attributes"]["preset_mode"] == "home"
    assert portal.holds.active("camera_101")["kind"] == "manual"
    await asyncio.sleep(3.1)
    r = await guest.post(f"/camera/api/{tok}/preset", json={"name": "Ana", "preset": "eco"})
    assert r.status == 200 and portal.holds.active("camera_101") is None
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_101_trv"]["attributes"]["preset_mode"] == "away"
    assert fake.states["climate.camera_101_trv"]["state"] == "heat"
    assert (await guest.post(f"/camera/api/{tok}/preset", json={"name": "Ana", "preset": "off"})).status == 400
    # Guests can never turn the thermostat off, even with mode changes allowed.
    portal.rooms["camera_101"].allow_mode_change = True
    assert (await guest.post(f"/camera/api/{tok}/mode", json={"name": "Ana", "hvac_mode": "off"})).status == 403


async def test_manual_end_goes_to_eco(env):
    fake, portal, guest, admin = env
    await admin.post("/api/rooms/camera_101/preset", json={"preset_mode": "comfort"})  # room settings: comfort
    tok = portal.tokens.token_for("camera_101")
    await guest.post(f"/camera/api/{tok}/preset", json={"name": "Ana", "preset": "heat"})
    _set_end(portal, "camera_101", -1)
    await portal.process_holds()
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_101_trv"]["attributes"]["preset_mode"] == "away"
    assert portal.audit.tail(1)[0]["action"] == "hold_end_eco"
    # A room without presets still goes back to its admin settings.
    await admin.post("/api/rooms/camera_102/temperature", json={"temperature": 19})
    tok2 = portal.tokens.token_for("camera_102")
    await guest.post(f"/camera/api/{tok2}/hold", json={"name": "Ana", "action": "start", "minutes": 60, "temperature": 23})
    _set_end(portal, "camera_102", -1)
    await portal.process_holds()
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_102"]["attributes"]["temperature"] == 19


async def test_view_only_room(env):
    fake, portal, guest, admin = env
    tok = portal.tokens.token_for("camera_101")
    row = await (await admin.post("/api/rooms/camera_101/view_only", json={"view_only": True})).json()
    assert row["view_only"] is True
    data = await (await guest.get(f"/camera/api/{tok}")).json()
    assert data["view_only"] is True and data["climate"]["current"] == 17.0  # status still visible (the room's sensor)
    for path, body in (("setpoint", {"temperature": 22}), ("preset", {"preset": "heat"}),
                       ("hold", {"action": "start"}), ("mode", {"hvac_mode": "heat"})):
        r = await guest.post(f"/camera/api/{tok}/{path}", json=body)
        assert r.status == 403 and (await r.json())["error"] == "view_only", path
    # The admin can still change it.
    assert (await admin.post("/api/rooms/camera_101/temperature", json={"temperature": 22})).status == 200
    await admin.post("/api/view_only_all", json={"view_only": False})
    assert (await guest.post(f"/camera/api/{tok}/setpoint", json={"name": "Ana", "temperature": 21})).status == 200
    await admin.post("/api/view_only_all", json={"view_only": True})
    assert all(portal.view_only(r) for r in portal.rooms)


async def test_heating_only_from_hvac_action(env):
    fake, portal, guest, _ = env
    attrs = dict(fake.states["climate.camera_101_trv"]["attributes"])
    attrs.pop("hvac_action", None)
    tok = portal.tokens.token_for("camera_101")

    async def heating():
        await asyncio.sleep(0.1)
        return (await (await guest.get(f"/camera/api/{tok}")).json())["climate"]["heating_on"]

    # Heat mode + Încălzire preset, but no hvac_action reported: no glow.
    await fake.set_state("climate.camera_101_trv", "heat", dict(attrs, preset_mode="home"))
    assert await heating() is False
    # Manual heating running while the valve is idle: still no glow.
    await guest.post(f"/camera/api/{tok}/hold", json={"name": "Ana", "action": "start", "minutes": 60})
    await fake.set_state("climate.camera_101_trv", "heat", dict(fake.states["climate.camera_101_trv"]["attributes"], hvac_action="idle"))
    assert await heating() is False
    await fake.set_state("climate.camera_101_trv", "heat", dict(fake.states["climate.camera_101_trv"]["attributes"], hvac_action="heating"))
    assert await heating() is True


async def test_start_uses_heat_preset(env):
    fake, portal, guest, admin = env
    await admin.post("/api/rooms/camera_101/mode", json={"hvac_mode": "off"})
    await admin.post("/api/rooms/camera_101/preset", json={"preset_mode": "away"})
    await asyncio.sleep(0.1)
    tok = portal.tokens.token_for("camera_101")
    from datetime import datetime, timedelta
    until = (datetime.now(portal.tz) + timedelta(hours=3)).strftime("%H:%M")
    r = await guest.post(f"/camera/api/{tok}/hold", json={"name": "Ana", "action": "start", "until": until})
    assert r.status == 200
    await asyncio.sleep(0.1)
    st = fake.states["climate.camera_101_trv"]
    assert st["state"] == "heat" and st["attributes"]["preset_mode"] == "home"
    assert portal.holds.active("camera_101") is not None


async def test_admin_sets_lead_time_per_room(env):
    fake, portal, guest, admin = env
    rows = {r["id"]: r for r in await (await admin.get("/api/rooms")).json()}
    assert rows["camera_204"]["lead_minutes"] == 120 and rows["camera_204"]["lead_source"] == "all"

    r = await admin.post("/api/rooms/camera_204/lead_time", json={"lead_minutes": 90})
    assert r.status == 200
    row = await r.json()
    assert row["lead_minutes"] == 90 and row["lead_source"] == "room"
    assert portal.schedules["camera_204"][0]["lead_minutes"] == 90
    assert fake.published["sensor.camera_204_next_precondition"]["attributes"]["lead_minutes"] == 90
    assert portal.audit.tail(1)[0]["action"] == "lead_time"

    # The HA helper is not read any more.
    await fake.set_state("input_number.camera_204_precondition_minutes", "20.0", {"unit_of_measurement": "min"})
    await asyncio.sleep(0.2)
    assert portal.lead_minutes(portal.rooms["camera_204"]) == 90

    tok = portal.tokens.token_for("camera_204")
    data = await (await guest.get(f"/camera/api/{tok}")).json()
    assert data["lead_minutes"] == 90 and all(e["lead_minutes"] in (90, None) for e in data["events"])

    for bad in (-5, 601, 12.5, "abc", True):
        assert (await admin.post("/api/rooms/camera_204/lead_time", json={"lead_minutes": bad})).status == 400
        assert (await admin.post("/api/lead_time_all", json={"lead_minutes": bad})).status == 400

    row = await (await admin.post("/api/rooms/camera_204/lead_time", json={"lead_minutes": None})).json()
    assert row["lead_source"] == "all" and row["lead_minutes"] == 120

    # All rooms: one value, replacing single-room values.
    await admin.post("/api/rooms/camera_101/lead_time", json={"lead_minutes": 30})
    rows = await (await admin.post("/api/lead_time_all", json={"lead_minutes": 60})).json()
    assert {r["id"]: (r["lead_minutes"], r["lead_source"]) for r in rows} == {
        "camera_101": (60, "all"), "camera_102": (60, "all"), "camera_204": (60, "all")}
    assert portal.schedules["camera_204"][0]["lead_minutes"] == 60
    from portal.holds import DefaultsStore
    assert DefaultsStore(portal.paths.room_settings).get("*") == {"lead_minutes": 60}
    rows = await (await admin.post("/api/lead_time_all", json={"lead_minutes": None})).json()
    assert all(r["lead_minutes"] == 120 for r in rows)


async def test_print_caption(env):
    _, portal, _, admin = env
    page = await (await admin.get("/print")).text()
    assert page.count('<div class="label">') == 3 and '<div class="label">Camera 204 - Termostat</div>' in page

    row = await (await admin.post("/api/rooms/camera_204/caption", json={"caption": "  Scan <me>  "})).json()
    assert row["print_caption"] == "Scan <me>" and row["own_caption"]
    page = await (await admin.get("/print?room=camera_204")).text()
    assert '<div class="label">Camera 204 - Scan &lt;me&gt;</div>' in page
    assert (await admin.post("/api/rooms/camera_204/caption", json={"caption": "x" * 81})).status == 400

    rows = await (await admin.post("/api/caption_all", json={"caption": "Termostat camera"})).json()
    assert all(r["print_caption"] == "Termostat camera" and not r["own_caption"] for r in rows)
    await admin.post("/api/rooms/camera_101/caption", json={"caption": ""})  # empty text is allowed
    assert portal.print_caption("camera_101") == ""
    row = await (await admin.post("/api/rooms/camera_101/caption", json={"caption": None})).json()
    assert row["print_caption"] == "Termostat camera"
    rows = await (await admin.post("/api/caption_all", json={"caption": None})).json()
    assert all(r["print_caption"] == "Termostat" for r in rows)


async def test_plant_view_and_link(env):
    fake, portal, _, admin = env
    p = await (await admin.get("/api/plant")).json()
    assert [(b["id"], [(c["entity_id"], c["name"]) for c in b["circuits"]]) for b in p["boilers"]] == [
        ("sala_plen", [("climate.sala_plen1", "Sala Plen")]), ("parter", [("climate.parter1", "Parter circuit 1")])
    ]
    r101 = next(r for r in p["rooms"] if r["room_id"] == "camera_101")
    assert r101["valve"] == "switch.camera_101_relay" and "valve" in r101["guessed"]
    assert r101["temperature"] == "sensor.camera_101_temperature" and r101["temp_now"] == 17.0
    assert "no_circuit" in r101["issues"]

    r = await admin.post("/api/plant/rooms/camera_101", json={"circuit": "climate.sala_plen1"})
    assert r.status == 200
    p = await r.json()
    assert next(r for r in p["rooms"] if r["room_id"] == "camera_101")["boiler"] == "sala_plen"
    assert p["boilers"][0]["circuits"][0]["rooms"] == ["camera_101"]
    assert (await admin.post("/api/plant/rooms/camera_101", json={"circuit": "climate.nope"})).status == 400
    assert (await admin.post("/api/plant/rooms/nope", json={"circuit": "climate.sala_plen1"})).status == 404
    assert portal.audit.tail(1)[0]["action"] == "plant_link"


async def test_heating_run_is_logged(env, monkeypatch):
    fake, portal, _, admin = env
    monkeypatch.setattr("portal.sessions.MIN_HEAT_S", 0)
    await admin.post("/api/plant/rooms/camera_101", json={"circuit": "climate.sala_plen1", "comfort": 18})
    await portal.log_tick()  # baseline: zone1 closed
    zone1 = fake.states["climate.sala_plen1"]
    await fake.set_state("climate.sala_plen1", "heat", dict(zone1["attributes"], preset_mode="Winter", heat_request=1.0))
    await asyncio.sleep(0.1)
    await portal.log_tick(int(time.time()) + 130)  # the open has held 2 minutes: confirmed
    await fake.set_state("switch.camera_101_relay", "on", {})
    for v in ("17.0", "17.5", "18.2"):
        await fake.set_state("sensor.camera_101_temperature", v, {"device_class": "temperature"})
    await asyncio.sleep(0.2)
    assert portal.datalog.last("circuit:climate.sala_plen1:on") == 1.0
    assert portal.datalog.last("valve:switch.camera_101_relay") == 1.0
    assert portal.datalog.last("room:camera_101:temp") == 18.2
    assert portal.datalog.last("outdoor") == 6.0
    await fake.set_state("climate.sala_plen1", "heat", dict(zone1["attributes"], preset_mode="Summer", heat_request=0.0))
    await asyncio.sleep(0.2)
    ids = await portal.log_tick(int(time.time()) + 180)  # a close is confirmed once it held 2 minutes
    assert len(ids) == 1
    rows = await (await admin.get("/api/sessions")).json()
    assert rows[0]["kind"] == "heat" and rows[0]["room"] == "camera_101" and rows[0]["circuit"] == "climate.sala_plen1"
    assert rows[0]["t_end"] == 18.2 and rows[0]["target"] == 18  # all samples share one second here
    r = await admin.post(f"/api/sessions/{rows[0]['id']}/note", json={"note": "Test A"})
    assert (await r.json())["note"] == "Test A"
    assert (await admin.post("/api/sessions/9999/note", json={"note": "x"})).status == 404
    keys = await (await admin.get("/api/samples")).json()
    assert "room:camera_101:temp" in keys
    series = await (await admin.get("/api/samples?key=room:camera_101:temp")).json()
    assert [v for _, v in series][-3:] == [17.0, 17.5, 18.2]
    page = await (await admin.get("/")).text()
    assert "static/plant.js?v=" in page and 'id="view-plant"' in page


async def test_start_estimates(env):
    fake, portal, _, admin = env
    d = await (await admin.get("/api/estimates")).json()
    assert d["circuits"] == [] and d["outdoor"] == 6.0
    assert [u["room"] for u in d["unlinked"]] == ["camera_204", "camera_101"]  # events, no circuit yet; soonest first
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature"})
    d = await (await admin.get("/api/estimates")).json()
    c = d["circuits"][0]
    e = c["estimate"]
    assert c["circuit"] == "climate.sala_plen1" and c["name"] == "Sala Plen" and c["boiler_name"] == "Sala Plen"
    assert e["room"] == "camera_204"
    assert e["event_summary"] == "Ședința consiliului" and e["target"] == 22  # the event's own target wins
    assert e["t_now"] == 17.0 and e["confidence"] == "none" and e["fixed_lead_min"] == 120
    assert e["lead_min"] == round(40 + 5 * 60 / 1.5 + 15)
    await portal.log_tick()
    hist = await (await admin.get("/api/estimates/history")).json()
    assert hist[0]["circuit"] == "climate.sala_plen1" and hist[0]["lead_min"] == e["lead_min"]


async def test_control_shadow_then_active(env):
    fake, portal, _, admin = env
    # camera_204's event starts in 29 min: with default model values its preheat window is open now.
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature",
                                                          "valve": "switch.camera_101_relay"})
    await portal.log_tick()
    view = await (await admin.get("/api/control")).json()
    sala = next(b for b in view["boilers"] if b["id"] == "sala_plen")
    d = sala["circuits"][0]["decision"]
    assert sala["mode"] == "shadow" and d["open"] and d["reason"] == "preheat" and d["detail"] == "camera_204"
    switched = [c for c in fake.service_calls if c["domain"] in ("climate", "switch", "automation")]
    assert switched == []  # shadow: nothing sent
    assert fake.published["sensor.heating_controller_heartbeat"]["attributes"]["active_boilers"] == []

    r = await admin.post("/api/control/boilers/sala_plen", json={"mode": "active", "takeover": ["automation.old_heating"]})
    assert r.status == 200
    await asyncio.sleep(0.2)
    assert fake.states["automation.old_heating"]["state"] == "off"
    await portal.log_tick()
    await asyncio.sleep(0.2)
    assert fake.states["climate.sala_plen1"]["attributes"]["preset_mode"] == "Winter"
    assert fake.states["switch.camera_101_relay"]["state"] == "on"
    hb = fake.published["sensor.heating_controller_heartbeat"]["attributes"]
    assert hb["active_boilers"] == ["sala_plen"] and hb["takeover_automations"] == ["automation.old_heating"]
    assert any(a["action"] == "control" and a["entity"] == "climate.sala_plen1" for a in portal.audit.tail(20))

    # Warm enough: wants to close, but one switch per 10 minutes.
    await fake.set_state("sensor.camera_101_temperature", "23.0", {"device_class": "temperature"})
    await asyncio.sleep(0.1)
    await portal.log_tick()
    d = portal.decisions["climate.sala_plen1"]
    assert not d.open and d.held and fake.states["climate.sala_plen1"]["attributes"]["preset_mode"] == "Winter"
    await portal.log_tick(int(time.time()) + 11 * 60)
    await asyncio.sleep(0.2)
    assert fake.states["climate.sala_plen1"]["attributes"]["preset_mode"] == "Summer"

    # The watchdog turns the old automation back on: the add-on steps back to shadow.
    await fake.set_state("automation.old_heating", "on", {"friendly_name": "Old heating"})
    await asyncio.sleep(0.1)
    await portal.log_tick()
    assert portal.control.boiler("sala_plen")["mode"] == "shadow"
    assert (await admin.post("/api/control/boilers/nope", json={"mode": "active"})).status == 404
    assert (await admin.post("/api/control/boilers/sala_plen", json={"mode": "maybe"})).status == 400


async def test_active_boiler_sets_the_event_target_on_the_thermostat(env):
    fake, portal, guest, admin = env
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature",
                                                          "valve": "switch.camera_101_relay"})
    await admin.post("/api/rooms/camera_204/temperature", json={"temperature": 16})  # room settings: 16 (like Eco)
    await asyncio.sleep(0.1)
    # Shadow mode: the add-on leaves the thermostat alone.
    await portal.process_holds()
    assert fake.states["climate.camera_204"]["attributes"]["temperature"] == 16
    await admin.post("/api/control/boilers/sala_plen", json={"mode": "active"})
    await fake.set_state("climate.camera_204", "heat", dict(fake.states["climate.camera_204"]["attributes"], hvac_action="idle"))
    await asyncio.sleep(0.1)
    await portal.log_tick()
    await asyncio.sleep(0.2)
    # camera_204's first event (target 22) is preheating: the thermostat shows its target.
    await portal.process_holds()
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_204"]["attributes"]["temperature"] == 22
    assert any(a["action"] == "event_on" and a["new"] == 22 for a in portal.audit.tail(5))
    tok = portal.tokens.token_for("camera_204")
    data = await (await guest.get(f"/camera/api/{tok}")).json()
    # The boiler heats the room although the thermostat reports idle; the temperature comes from the linked sensor.
    assert data["climate"]["heating_on"] and data["climate"]["target"] == 22
    assert data["climate"]["current"] == float(fake.states["sensor.camera_101_temperature"]["state"])
    # Once per event: a staff change during the event stays.
    await admin.post("/api/rooms/camera_204/temperature", json={"temperature": 21})
    await portal.process_holds()
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_204"]["attributes"]["temperature"] == 21


async def test_forecast_sensors_notifications_and_lead_mode(env):
    fake, portal, _, admin = env
    portal.options.weather_entity = "weather.home"
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature"})
    await admin.post("/api/plant/rooms/camera_101", json={"circuit": "climate.parter1", "temperature": "sensor.missing"})
    await portal.log_tick()
    await asyncio.sleep(0.2)
    d = await (await admin.get("/api/estimates")).json()
    assert d["forecast"] and d["circuits"][0]["estimate"]["outdoor"] == -2.0
    nxt = fake.published["sensor.heating_sala_plen1_next_start"]
    assert nxt["attributes"]["room"] == "camera_204" and nxt["state"] != "unknown"
    assert fake.published["sensor.heating_sala_plen1_decision"]["attributes"]["mode"] == "shadow"
    assert any("Camera 101" in n["message"] for n in fake.notifications)  # sensor.missing is offline
    n = len(fake.notifications)
    await portal.log_tick()
    assert len(fake.notifications) == n  # not repeated within the cooldown

    # Preconditioning follows the estimated start.
    fixed = fake.published["sensor.camera_204_next_precondition"]["attributes"]["lead_minutes"]
    r = await admin.post("/api/lead_mode", json={"mode": "estimated"})
    assert (await r.json())["lead_mode"] == "estimated"
    await asyncio.sleep(0.2)
    lead = fake.published["sensor.camera_204_next_precondition"]["attributes"]["lead_minutes"]
    assert fixed == 120 and lead == portal.room_leads["camera_204"] and lead != 120
    rooms = await (await admin.get("/api/rooms")).json()
    assert next(x for x in rooms if x["id"] == "camera_204")["lead_source"] == "estimated"
    await admin.post("/api/lead_mode", json={"mode": "fixed"})
    await asyncio.sleep(0.2)
    assert fake.published["sensor.camera_204_next_precondition"]["attributes"]["lead_minutes"] == 120
    assert (await admin.post("/api/lead_mode", json={"mode": "sometimes"})).status == 400


async def test_experiment_runs_and_labels_runs(env, monkeypatch):
    fake, portal, _, admin = env
    monkeypatch.setattr("portal.sessions.MIN_HEAT_S", 0)
    # Parter circuit with room 101 (its event is tomorrow afternoon).
    await admin.post("/api/plant/rooms/camera_101", json={"circuit": "climate.parter1"})
    now = int(time.time())
    r = await admin.post("/api/control/experiments/climate.parter1", json={"start": now})
    assert r.status == 400 and "Activ" in (await r.json())["error"]
    await admin.post("/api/control/boilers/parter", json={"mode": "active"})
    r = await admin.post("/api/control/experiments/climate.parter1", json={"start": now + 2 * 86400})
    assert r.status == 400 and "în timpul testului" in (await r.json())["error"]  # tomorrow's check-in overlaps
    r = await admin.post("/api/control/experiments/climate.parter1", json={"start": now, "rise": 1, "max_hours": 1, "cool_hours": 0.5})
    assert r.status == 200
    await portal.log_tick(now)
    await asyncio.sleep(0.2)
    assert portal.decisions["climate.parter1"].reason == "test_a"
    assert fake.states["climate.parter1"]["attributes"]["preset_mode"] == "Winter"
    await fake.set_state("sensor.camera_101_temperature", "18.1", {"device_class": "temperature"})
    await asyncio.sleep(0.1)
    await portal.log_tick(now + 11 * 60)
    await asyncio.sleep(0.2)
    assert portal.decisions["climate.parter1"].reason == "test_b"
    assert fake.states["climate.parter1"]["attributes"]["preset_mode"] == "Summer"
    await portal.log_tick(now + 11 * 60 + 1800)  # finalizes the heat run of test A and ends the test
    rows = await (await admin.get("/api/sessions")).json()
    assert rows and rows[0]["kind"] == "heat" and rows[0]["note"] == "Test A"
    view = await (await admin.get("/api/control")).json()
    assert view["experiment_log"][0]["status"] == "done"
    assert next(c for b in view["boilers"] for c in b["circuits"] if c["entity_id"] == "climate.parter1")["experiment"] is None


async def test_late_preheat_is_reported_once(env):
    fake, portal, _, admin = env
    # camera_204's event starts in 29 min; at 17 °C for a 22 °C target the default model needs hours.
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature"})
    zone = fake.states["climate.sala_plen1"]
    await fake.set_state("climate.sala_plen1", "heat", dict(zone["attributes"], preset_mode="Winter"))
    await asyncio.sleep(0.1)
    await portal.log_tick()
    d = portal.decisions["climate.sala_plen1"]
    assert d.reason == "preheat" and d.progress["status"] == "late"
    assert fake.published["sensor.heating_sala_plen1_decision"]["attributes"]["late"] is True
    late = [n for n in fake.notifications if n.get("title") == "Preîncălzirea întârzie"]
    assert len(late) == 1 and "Camera 204" in late[0]["message"]
    await portal.log_tick()
    assert len([n for n in fake.notifications if n.get("title") == "Preîncălzirea întârzie"]) == 1


async def test_unreadable_calendar_keeps_the_schedule(env):
    """28.11.2026: a calendar reload made calendar.p07_sala_plen unavailable for a second; the add-on read
    it then, got no events, ended the preheat and closed the circuit for 10 minutes."""
    fake, portal, _, _ = env
    before = list(portal.schedules["camera_204"])
    assert before
    await fake.set_state("calendar.camera_204", "unavailable", {})
    await asyncio.sleep(0.2)  # the state change asks for a refresh
    await portal.refresh_schedule("camera_204")
    assert portal.schedules["camera_204"] == before
    await fake.set_state("calendar.camera_204", "off", {})
    await asyncio.sleep(0.2)
    fake.failing_calendars.add("calendar.camera_204")  # available, but the read fails
    await portal.refresh_schedule("camera_204")
    assert portal.schedules["camera_204"] == before
    fake.failing_calendars.clear()
    fake.calendars["calendar.camera_204"] = []  # readable and really empty now: that is applied
    await portal.refresh_schedule("camera_204")
    assert portal.schedules["camera_204"] == []


async def test_maintain_temperature_between_meetings(env):
    fake, portal, _, admin = env
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature"})
    r = await admin.post("/api/rooms/camera_204/maintain", json={"temperature": 17.24})
    row = await r.json()
    assert r.status == 200 and row["maintain_temp"] == 17.2 and row["circuit"] == "climate.sala_plen1"
    r = await admin.post("/api/rooms/camera_204/maintain", json={"temperature": 17.0})
    assert (await admin.post("/api/rooms/camera_204/maintain", json={"temperature": 40})).status == 400
    # No event running and the room at 17.0: keeps it (closed, at the floor). At 16.5 it opens to maintain.
    portal.schedules["camera_204"] = []
    await fake.set_state("sensor.camera_101_temperature", "16.5", {"device_class": "temperature"})
    await asyncio.sleep(0.1)
    await portal.log_tick()
    d = portal.decisions["climate.sala_plen1"]
    assert d.open and d.reason == "maintain" and d.rooms[0].floor == 17.0
    assert portal.audit.tail(5)[0]["action"] == "maintain_temp" or any(a["action"] == "maintain_temp" for a in portal.audit.tail(10))
    r = await admin.post("/api/rooms/camera_204/maintain", json={"temperature": None})
    assert (await r.json())["maintain_temp"] is None
    await portal.log_tick()
    assert portal.decisions["climate.sala_plen1"].reason == "idle"


async def test_manual_heating_opens_the_circuit(env):
    fake, portal, _, admin = env
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature"})
    await admin.post("/api/rooms/camera_204/maintain", json={"temperature": 14.0})
    portal.schedules["camera_204"] = []
    await fake.set_state("sensor.camera_101_temperature", "15.5", {"device_class": "temperature"})
    await asyncio.sleep(0.1)
    await portal.log_tick()
    assert portal.decisions["climate.sala_plen1"].reason == "idle"
    await admin.post("/api/rooms/camera_204/hold", json={"action": "start", "minutes": 60, "temperature": 21})
    await asyncio.sleep(0.1)
    assert portal.manual_target("camera_204") == 21
    await portal.log_tick()
    d = portal.decisions["climate.sala_plen1"]
    assert d.open and d.reason == "manual" and d.detail == "camera_204"
    await admin.post("/api/rooms/camera_204/hold", json={"action": "stop"})
    await portal.log_tick()
    assert portal.decisions["climate.sala_plen1"].reason == "idle"


async def test_boiler_floors_from_the_admin_page(env):
    fake, portal, _, admin = env
    p = await (await admin.get("/api/plant")).json()
    assert {f["id"] for f in p["floors"]} == {"etaj_1", "etaj_2"}
    assert "sensor.camera_101_temperature" in p["candidates"]["sensors"]
    assert p["candidates"]["sensor_values"]["sensor.camera_101_temperature"] == 17.0
    assert "climate.camera_204" in p["candidates"]["sensors"]  # a room thermostat's own reading
    assert "climate.sala_plen1" not in p["candidates"]["sensors"]  # never a boiler circuit
    r = await admin.post("/api/plant/boilers/parter", json={"floors": ["etaj_1"]})
    p = await r.json()
    links = {x["room_id"]: x for x in p["rooms"]}
    assert links["camera_101"]["circuit"] == "climate.parter1" and "circuit" in links["camera_101"]["guessed"]
    assert links["camera_102"]["circuit"] == "climate.parter1" and links["camera_204"]["circuit"] is None
    assert next(b for b in p["boilers"] if b["id"] == "parter")["floors"] == ["etaj_1"]
    assert (await admin.post("/api/plant/boilers/parter", json={"floors": ["mars"]})).status == 400
    assert (await admin.post("/api/plant/boilers/nope", json={"floors": []})).status == 404
    assert portal.audit.tail(1)[0]["action"] == "boiler_floors"


async def test_frost_is_only_an_alert(env):
    fake, portal, _, admin = env
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature"})
    portal.schedules["camera_204"] = []
    await fake.set_state("sensor.camera_101_temperature", "4.0", {"device_class": "temperature"})
    await asyncio.sleep(0.1)
    await portal.log_tick()
    assert not portal.decisions["climate.sala_plen1"].open  # below frost_temp, no Eco: nothing is switched
    rows = {r["id"]: r for r in await (await admin.get("/api/rooms")).json()}
    assert rows["camera_204"]["below_frost"] and rows["camera_204"]["room_temp"] == 4.0
    plant = await (await admin.get("/api/plant")).json()
    assert any(r["room_id"] == "camera_204" and r["below_frost"] for r in plant["rooms"])
    assert any(a["action"] == "notify" and "antiîngheț" in a["new"] for a in portal.audit.tail(20))
    # Eco is what keeps a room warm.
    await admin.post("/api/rooms/camera_204/maintain", json={"temperature": 8.0})
    await portal.log_tick()
    d = portal.decisions["climate.sala_plen1"]
    assert d.open and d.reason == "maintain"


async def test_warm_enough_pauses_the_running_event(env):
    fake, portal, guest, admin = env
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature"})
    now = datetime.now(portal.tz)
    ev = {"summary": "Curs yoga", "all_day": False, "start": (now - timedelta(minutes=30)).isoformat(),
          "end": (now + timedelta(minutes=90)).isoformat(), "precondition_start": (now - timedelta(minutes=60)).isoformat(),
          "target": 22.0, "target_set": True}
    portal.schedules["camera_204"] = [ev]
    await fake.set_state("sensor.camera_101_temperature", "21.2", {"device_class": "temperature"})
    await asyncio.sleep(0.1)
    tok = portal.tokens.token_for("camera_204")
    data = await (await guest.get(f"/camera/api/{tok}")).json()
    assert data["event_now"]["summary"] == "Curs yoga" and data["pause"] is None
    # No event running in camera_101: nothing to pause.
    r = await guest.post(f"/camera/api/{portal.tokens.token_for('camera_101')}/hold", json={"name": "Ana", "action": "pause"})
    assert r.status == 400 and (await r.json())["error"] == "no_event"

    # The guests stop it until the event ends: the room asks the circuit for nothing.
    r = await guest.post(f"/camera/api/{tok}/hold", json={"name": "Ana", "action": "pause"})
    assert r.status == 200
    room = (await r.json())["room"]
    assert room["pause"]["until"] == ev["end"] and room["pause"]["by"] == "guest" and room["pause"]["resume_below"] == 20.0
    assert any(a["action"] == "heating_paused" for a in portal.audit.tail(5))
    await portal.log_tick()
    need = next(n for n in portal.decisions["climate.sala_plen1"].rooms if n.room == "camera_204")
    assert not need.heat and need.reason == "paused"
    row = next(x for x in await (await admin.get("/api/rooms")).json() if x["id"] == "camera_204")
    assert row["pause"]["summary"] == "Curs yoga"

    # The admin starts it again: the thermostat goes back to the event's target.
    r = await admin.post("/api/rooms/camera_204/hold", json={"action": "resume"})
    assert r.status == 200 and (await r.json())["pause"] is None
    assert fake.states["climate.camera_204"]["attributes"]["temperature"] == 22
    assert any(a["action"] == "heating_resumed" and a["reason"] == "manual" for a in portal.audit.tail(5))
    r = await admin.post("/api/rooms/camera_204/hold", json={"action": "resume"})
    assert r.status == 400

    # "Only 1 h", then the room cools 2 °C under the target: it heats again by itself.
    portal._last_change.clear()  # guests: one change per room every few seconds
    r = await guest.post(f"/camera/api/{tok}/hold", json={"name": "Ana", "action": "pause", "minutes": 60})
    until = datetime.fromisoformat((await r.json())["room"]["pause"]["until"])
    assert abs((until - now).total_seconds() - 3600) < 120
    await fake.set_state("sensor.camera_101_temperature", "19.9", {"device_class": "temperature"})
    await asyncio.sleep(0.1)
    await portal.process_holds()
    assert portal.pauses.get("camera_204") is None
    assert any(a["action"] == "heating_resumed" and a["reason"] == "cold" for a in portal.audit.tail(5))

    # A pause ends by itself with its event.
    portal._last_change.clear()
    await guest.post(f"/camera/api/{tok}/hold", json={"name": "Ana", "action": "pause"})
    portal.schedules["camera_204"] = [dict(ev, end=(now - timedelta(minutes=1)).isoformat())]
    await portal.process_holds()
    assert portal.pauses.get("camera_204") is None

    # View-only rooms cannot pause.
    portal.schedules["camera_204"] = [ev]
    await admin.post("/api/rooms/camera_204/view_only", json={"view_only": True})
    portal._last_change.clear()
    r = await guest.post(f"/camera/api/{tok}/hold", json={"name": "Ana", "action": "pause"})
    assert r.status == 403


async def test_log_says_who_or_what_heats_the_room(env):
    fake, portal, guest, admin = env
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature"})
    tok = portal.tokens.token_for("camera_204")
    # The room page asks for the person's name with every change.
    for name in (None, "", "  ", "A"):
        body = {"action": "start"} if name is None else {"action": "start", "name": name}
        r = await guest.post(f"/camera/api/{tok}/hold", json=body)
        assert r.status == 400 and (await r.json())["error"] == "name_required"
    assert portal.holds.active("camera_204") is None

    now = datetime.now(portal.tz)
    ev = {"summary": "Curs yoga", "all_day": False, "start": (now - timedelta(minutes=30)).isoformat(),
          "end": (now + timedelta(minutes=90)).isoformat(), "precondition_start": (now - timedelta(minutes=60)).isoformat(),
          "target": 22.0, "target_set": True}
    portal.schedules["camera_204"] = [ev]
    await fake.set_state("sensor.camera_101_temperature", "21.0", {"device_class": "temperature"})
    await asyncio.sleep(0.1)
    await portal.log_tick()
    cause = portal.heat_causes.get("camera_204")
    assert cause["cause"] == "event" and cause["summary"] == "Curs yoga"
    start = next(a for a in portal.audit.tail(10, "camera_204") if a["action"] == "heat_start")
    assert start["cause"] == "event" and start["summary"] == "Curs yoga" and start["client"] == "controller"
    await portal.log_tick()
    assert sum(a["action"] == "heat_start" for a in portal.audit.tail(20, "camera_204")) == 1  # logged once

    # "Warm enough" from the room page: the stop is logged at once, with who asked for it.
    r = await guest.post(f"/camera/api/{tok}/hold", json={"name": " Ana\n Pop ", "action": "pause"})
    assert r.status == 200 and (await r.json())["room"]["pause"]["name"] == "Ana Pop"
    assert next(a for a in portal.audit.tail(5) if a["action"] == "heating_paused")["name"] == "Ana Pop"
    await portal.log_tick()
    assert portal.heat_causes.get("camera_204") is None
    stop = portal.audit.tail(1, "camera_204")[0]
    assert stop["action"] == "heat_stop" and stop["cause"] == "event" and stop["reason"] == "paused"

    # Manual heating started from the room page: the log and the room show the guest's name.
    portal.schedules["camera_204"] = []
    portal._last_change.clear()
    r = await guest.post(f"/camera/api/{tok}/hold", json={"name": "Ion", "action": "start", "temperature": 23})
    assert r.status == 200
    hold = (await r.json())["room"]["holds"][0]
    assert hold["by"] == "guest" and hold["name"] == "Ion"
    assert next(a for a in portal.audit.tail(5) if a["action"] == "heating_on")["name"] == "Ion"
    await portal.log_tick()
    row = next(x for x in await (await admin.get("/api/rooms")).json() if x["id"] == "camera_204")
    assert row["heat_cause"]["cause"] == "manual" and row["heat_cause"]["name"] == "Ion" and row["heat_cause"]["by"] == "guest"

    # Stopped by the admin (named by HA ingress); the room counts as stopped only after a while without a reason.
    r = await admin.post("/api/rooms/camera_204/hold", json={"action": "stop"}, headers={"X-Remote-User-Display-Name": "Dani"})
    assert r.status == 200
    assert portal.audit.tail(1, "camera_204")[0]["name"] == "Dani"
    await portal.log_tick()
    assert portal.heat_causes.get("camera_204")["idle_since"]
    assert portal.audit.tail(1, "camera_204")[0]["action"] != "heat_stop"
    portal.heat_causes.update("camera_204", idle_since=(now - timedelta(minutes=30)).isoformat())
    await portal.log_tick()
    stop = portal.audit.tail(1, "camera_204")[0]
    assert stop["action"] == "heat_stop" and stop["cause"] == "manual" and stop["name"] == "Ion"
    assert portal.heat_causes.get("camera_204") is None


async def test_rooms_show_when_preheat_reaches_the_target(env):
    from portal.controller import Decision
    fake, portal, _, admin = env
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature"})
    d = Decision("climate.sala_plen1", "parter", True, "preheat", "camera_204", [])
    d.progress = {"status": "late", "arrival": 1_800_000_000, "rate": 1.2, "room": "camera_204", "event_start": 1_799_990_000, "target": 22.0}
    portal.decisions["climate.sala_plen1"] = d
    rows = {r["id"]: r for r in await (await admin.get("/api/rooms")).json()}
    assert rows["camera_204"]["preheat_progress"]["status"] == "late"
    assert rows["camera_204"]["preheat_progress"]["arrival"] == 1_800_000_000
    assert rows["camera_101"]["preheat_progress"] is None
    d.reason = "event"
    rows = {r["id"]: r for r in await (await admin.get("/api/rooms")).json()}
    assert rows["camera_204"]["preheat_progress"] is None


async def test_blocked_boiler_stays_off_and_rooms_show_maintenance(env):
    fake, portal, guest, admin = env
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature",
                                                          "valve": "switch.camera_101_relay"})
    await admin.post("/api/control/boilers/sala_plen", json={"mode": "active", "takeover": ["automation.old_heating"]})
    await portal.log_tick()
    await asyncio.sleep(0.2)
    assert fake.states["climate.sala_plen1"]["attributes"]["preset_mode"] == "Winter"  # preheating camera_204

    # Blocked for maintenance: closed at once (no 10-minute wait), valves too, whatever the rooms ask for.
    r = await admin.post("/api/control/boilers/sala_plen", json={"mode": "blocked", "message": "Revizie centrală până joi."})
    assert r.status == 200
    assert fake.states["automation.old_heating"]["state"] == "off"
    await portal.log_tick()
    await asyncio.sleep(0.2)
    assert fake.states["climate.sala_plen1"]["attributes"]["preset_mode"] == "Summer"
    assert fake.states["switch.camera_101_relay"]["state"] == "off"
    d = portal.decisions["climate.sala_plen1"]
    assert not d.open and d.reason == "blocked"
    hb = fake.published["sensor.heating_controller_heartbeat"]["attributes"]
    assert hb["blocked_boilers"] == ["sala_plen"] and hb["takeover_automations"] == ["automation.old_heating"]
    await portal.log_tick()  # seen closed

    # Started from the boiler panel: closed again at the next tick, logged and notified.
    await fake.set_state("climate.sala_plen1", "heat", dict(fake.states["climate.sala_plen1"]["attributes"], preset_mode="Winter"))
    await asyncio.sleep(0.1)
    await portal.log_tick()
    await asyncio.sleep(0.2)
    assert fake.states["climate.sala_plen1"]["attributes"]["preset_mode"] == "Summer"
    assert any(a["action"] == "blocked_override" and a["entity"] == "climate.sala_plen1" for a in portal.audit.tail(10))
    assert any(c["domain"] in ("persistent_notification", "notify") for c in fake.service_calls)

    # The room pages show the message; guests cannot change anything.
    tok = portal.tokens.token_for("camera_204")
    data = await (await guest.get(f"/camera/api/{tok}")).json()
    assert data["maintenance"]["message"] == "Revizie centrală până joi."
    r = await guest.post(f"/camera/api/{tok}/hold", json={"name": "Ana", "action": "start"})
    assert r.status == 403 and (await r.json())["error"] == "maintenance"
    row = next(x for x in await (await admin.get("/api/rooms")).json() if x["id"] == "camera_204")
    assert row["maintenance"]["boiler"] and portal.heat_causes.get("camera_204") is None
    assert any(a["action"] == "maintenance_message" for a in portal.audit.tail(20))

    # Back to active: rooms can change again.
    await admin.post("/api/control/boilers/sala_plen", json={"mode": "active"})
    assert (await (await guest.get(f"/camera/api/{tok}")).json())["maintenance"] is None
    assert portal.control.boiler("sala_plen")["message"] == "Revizie centrală până joi."  # kept for next time


async def test_running_event_missing_for_a_moment_is_not_deleted(env):
    # P07, 14.12.2026 09:00: the local calendar reloaded and answered with no events for 10 minutes;
    # the add-on took the running event as deleted and switched the thermostat off for the rest of it.
    fake, portal, _, admin = env
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature"})
    await admin.post("/api/control/boilers/sala_plen", json={"mode": "active"})
    await admin.post("/api/rooms/camera_204/temperature", json={"temperature": 16})
    now = datetime.now(portal.tz)
    ev = {"summary": "Repetiție", "all_day": False, "start": (now - timedelta(minutes=60)).isoformat(),
          "end": (now + timedelta(minutes=60)).isoformat(), "precondition_start": (now - timedelta(minutes=90)).isoformat(),
          "target": 19.0, "target_set": True}
    portal.schedules["camera_204"] = [ev]
    await portal.process_holds()
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_204"]["attributes"]["temperature"] == 19
    restores = lambda: [a for a in portal.audit.tail(50, "camera_204") if a["action"] in ("restore_default", "heating_off", "setback")]
    portal.schedules["camera_204"] = []  # the calendar reloads
    await portal._process_event_ends(now + timedelta(minutes=1))
    await portal._process_event_ends(now + timedelta(minutes=10))
    assert restores() == [] and fake.states["climate.camera_204"]["attributes"]["temperature"] == 19
    portal.schedules["camera_204"] = [ev]  # back after 10 minutes: nothing happened
    await portal._process_event_ends(now + timedelta(minutes=11))
    assert restores() == [] and not portal._missing_events
    # Really deleted: after 15 minutes the room goes back to its settings ...
    portal.schedules["camera_204"] = []
    await portal._process_event_ends(now + timedelta(minutes=12))
    await portal._process_event_ends(now + timedelta(minutes=28))
    await asyncio.sleep(0.1)
    assert [a["reason"] for a in restores()] == ["event_removed"]
    assert fake.states["climate.camera_204"]["attributes"]["temperature"] == 16
    # ... and if it comes back after all, its target is set again.
    portal.schedules["camera_204"] = [ev]
    await portal.process_holds()
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_204"]["attributes"]["temperature"] == 19


def test_parse_owner():
    from portal.schedule import parse_owner
    assert parse_owner("target: 22\nOrganizator: 001 Serviciu plen") == "001 Serviciu plen"
    assert parse_owner("owner: Ana") == "Ana" and parse_owner("") == ""


async def test_linked_heating_follows_the_source_event(env):
    fake, portal, _, admin = env
    for rid in ("camera_101", "camera_102"):
        await admin.post(f"/api/plant/rooms/{rid}", json={"circuit": "climate.sala_plen1", "category": "event",
                                                         "temperature": "sensor.camera_101_temperature"})
    r = await admin.post("/api/rooms/camera_204/linked", json={"match": "001 Serviciu plen", "rooms": ["camera_101", "camera_102", "camera_204"]})
    row = await r.json()
    lk = row["linked"]
    assert lk["rooms"] == ["camera_101", "camera_102"]  # never the room itself
    assert [e["summary"] for e in lk["events"]] == ["Prezentare client"] and lk["events"][0]["owner"] == "001 Serviciu plen"
    start = lk["events"][0]["start"]

    def linked(rid):
        return [e for e in portal.schedules.get(rid, []) if e.get("linked_from") == "camera_204"]
    ev = linked("camera_101")
    assert len(ev) == 1 and ev[0]["start"] == start and ev[0]["target_set"] is False
    assert portal.event_target_for("camera_101", ev[0]) == portal.options.default_target_temp  # not the source's 22
    assert any(e["summary"] == "Check-in oaspete" for e in portal.schedules["camera_101"])  # its own events stay
    lead = portal.lead_minutes(portal.rooms["camera_101"])
    assert ev[0]["precondition_start"] == (datetime.fromisoformat(start) - timedelta(minutes=lead)).isoformat()
    # Each room gets its own preheat estimate for the linked event.
    est = portal.estimates()
    rooms = {(e["room"], e["event_summary"]) for c in est["circuits"] for e in c["rooms"]}
    assert ("camera_101", "Prezentare client") in rooms and ("camera_102", "Prezentare client") in rooms
    rows = {x["id"]: x for x in await (await admin.get("/api/rooms")).json()}
    assert any(e.get("linked_from_name") == "Camera 204" for e in rows["camera_101"]["events"])

    # This event only: camera_102 alone; then back to the rule.
    row = await (await admin.post("/api/rooms/camera_204/linked/event", json={"start": start, "rooms": ["camera_102"]})).json()
    assert row["linked"]["events"][0]["custom"] and linked("camera_101") == [] and len(linked("camera_102")) == 1
    await admin.post("/api/rooms/camera_204/linked/event", json={"start": start, "rooms": None})
    assert len(linked("camera_101")) == 1
    assert (await admin.post("/api/rooms/camera_204/linked/event", json={"start": "2020-01-01T00:00:00+02:00", "rooms": []})).status == 404

    # The calendar is read again (the sync rewrote it): the linked events stay; when the event goes away, so do they.
    await portal.refresh_schedule("camera_204")
    assert len(linked("camera_101")) == 1
    fake.calendars["calendar.camera_204"] = [e for e in fake.calendars["calendar.camera_204"] if e["summary"] != "Prezentare client"]
    await portal.refresh_schedule("camera_204")
    assert linked("camera_101") == [] and linked("camera_102") == []
    assert any(a["action"] == "linked_rule" for a in portal.audit.tail(20, "camera_204"))
    # No rule any more.
    row = await (await admin.post("/api/rooms/camera_204/linked", json={"match": "", "rooms": []})).json()
    assert row["linked"] == {"match": "", "rooms": [], "events": []}


async def test_thermostats_mode_sets_room_thermostats_and_leaves_circuits_alone(env):
    # Every room's ESPHome thermostat switches its relay and asks the boiler for heat by itself: the add-on only
    # sets the thermostats (event target from the preheat start, then Eco), never circuits or valves.
    fake, portal, _, admin = env
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature",
                                                          "valve": "switch.camera_101_relay"})
    await admin.post("/api/plant/rooms/camera_101", json={"circuit": "climate.sala_plen1", "category": "event"})
    await admin.post("/api/rooms/camera_204/temperature", json={"temperature": 16})
    r = await admin.post("/api/control/boilers/sala_plen", json={"mode": "thermostats", "takeover": ["automation.old_heating"]})
    assert r.status == 200
    await asyncio.sleep(0.1)
    assert fake.states["automation.old_heating"]["state"] == "off"  # taken over, as in active
    preset_before = fake.states["climate.sala_plen1"]["attributes"]["preset_mode"]
    await fake.set_state("switch.camera_101_relay", "on", {})  # the thermostat opened its relay
    await asyncio.sleep(0.1)
    fake.service_calls.clear()
    await portal.log_tick()
    await asyncio.sleep(0.2)
    sent = [(c["domain"], c["service"], (c.get("target") or {}).get("entity_id")) for c in fake.service_calls]
    assert not [s for s in sent if s[2] in ("climate.sala_plen1", "switch.camera_101_relay")], sent
    assert fake.states["climate.sala_plen1"]["attributes"]["preset_mode"] == preset_before
    assert fake.states["switch.camera_101_relay"]["state"] == "on"  # not closed by the add-on
    hb = fake.published["sensor.heating_controller_heartbeat"]["attributes"]
    assert hb["thermostat_boilers"] == ["sala_plen"] and hb["active_boilers"] == [] and hb["takeover_automations"] == ["automation.old_heating"]

    # camera_204's event is preheating: its thermostat gets the event's target.
    await portal.process_holds()
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_204"]["attributes"]["temperature"] == 22

    # Eco on camera_101 (nothing running there): put on its thermostat at once.
    row = await (await admin.post("/api/rooms/camera_101/maintain", json={"temperature": 17.5})).json()
    assert row["maintain_temp"] == 17.5
    await asyncio.sleep(0.1)
    st = fake.states["climate.camera_101_trv"]
    assert st["state"] == "heat" and st["attributes"]["temperature"] == 17.5
    # Manual heating, then stopped: back to Eco, not the away preset.
    await admin.post("/api/rooms/camera_101/hold", json={"action": "start", "minutes": 60, "temperature": 21})
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_101_trv"]["attributes"]["temperature"] == 21
    await admin.post("/api/rooms/camera_101/hold", json={"action": "stop"})
    await asyncio.sleep(0.1)
    st = fake.states["climate.camera_101_trv"]
    assert st["attributes"]["temperature"] == 17.5 and st["attributes"]["preset_mode"] != "away"
    assert any(a["action"] == "restore_eco" for a in portal.audit.tail(10, "camera_101"))

    # A taken-over automation turned back on (watchdog): back to shadow, as in active.
    await fake.set_state("automation.old_heating", "on", {"friendly_name": "Old heating"})
    await asyncio.sleep(0.1)
    await portal.log_tick()
    assert portal.control.boiler("sala_plen")["mode"] == "shadow"


async def test_blocked_boiler_turns_room_thermostats_off_and_back(env):
    # Thermostats ask the boiler for heat themselves, so maintenance turns them off (and keeps them off).
    fake, portal, _, admin = env
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature"})
    await admin.post("/api/plant/rooms/camera_101", json={"circuit": "climate.sala_plen1", "category": "event"})
    await admin.post("/api/control/boilers/sala_plen", json={"mode": "thermostats"})
    await admin.post("/api/rooms/camera_101/maintain", json={"temperature": 17.5})
    await asyncio.sleep(0.1)
    await admin.post("/api/control/boilers/sala_plen", json={"mode": "blocked", "message": "Revizie"})
    await portal.log_tick()
    await asyncio.sleep(0.2)
    assert fake.states["climate.camera_204"]["state"] == "off" and fake.states["climate.camera_101_trv"]["state"] == "off"
    await portal.log_tick()  # seen off
    # Switched on from the device: off again, logged and notified.
    await fake.set_state("climate.camera_204", "heat", fake.states["climate.camera_204"]["attributes"])
    await asyncio.sleep(0.1)
    n_before = len(fake.notifications)
    await portal.log_tick()
    await asyncio.sleep(0.2)
    assert fake.states["climate.camera_204"]["state"] == "off"
    assert any(a["action"] == "blocked_thermostat_on" for a in portal.audit.tail(20, "camera_204"))
    assert len(fake.notifications) > n_before
    # Manual heating from the admin page does not switch a blocked room's thermostat on.
    await admin.post("/api/rooms/camera_101/hold", json={"action": "start", "minutes": 60, "temperature": 22})
    await asyncio.sleep(0.1)
    assert fake.states["climate.camera_101_trv"]["state"] == "off"
    await admin.post("/api/rooms/camera_101/hold", json={"action": "stop"})
    # Unblocked: camera_204's preheating event gets its target, camera_101 its Eco.
    await admin.post("/api/control/boilers/sala_plen", json={"mode": "thermostats"})
    await asyncio.sleep(0.2)
    assert fake.states["climate.camera_204"]["state"] == "heat" and fake.states["climate.camera_204"]["attributes"]["temperature"] == 22
    st = fake.states["climate.camera_101_trv"]
    assert st["state"] == "heat" and st["attributes"]["temperature"] == 17.5


async def test_thermostats_mode_heating_status_comes_from_the_thermostat(env):
    # The boiler's circuit stays on Winter all the time: a room heats only when its thermostat says so.
    fake, portal, _, admin = env
    await admin.post("/api/plant/rooms/camera_204", json={"circuit": "climate.sala_plen1", "temperature": "sensor.camera_101_temperature"})
    await admin.post("/api/control/boilers/sala_plen", json={"mode": "thermostats"})
    await fake.set_state("climate.sala_plen1", "heat", {**fake.states["climate.sala_plen1"]["attributes"], "preset_mode": "Winter"})
    a = {**fake.states["climate.camera_204"]["attributes"], "hvac_action": "idle"}
    await fake.set_state("climate.camera_204", "heat", a)
    await asyncio.sleep(0.1)
    await portal.log_tick()
    rooms = {r["id"]: r for r in (await (await admin.get("/api/rooms")).json())}
    assert rooms["camera_204"]["circuit_on"] is False and rooms["camera_204"]["heating_on"] is False
    await fake.set_state("climate.camera_204", "heat", {**a, "hvac_action": "heating"})
    await asyncio.sleep(0.1)
    rooms = {r["id"]: r for r in (await (await admin.get("/api/rooms")).json())}
    assert rooms["camera_204"]["circuit_on"] is True and rooms["camera_204"]["heating_on"] is True


def test_sticker_label_uses_the_room_code():
    from portal.web import sticker_label
    assert sticker_label("P01 - Parter sala copii") == "P01 - Termostat"
    assert sticker_label("107- Sală tehnică răcire") == "107 - Termostat"
    assert sticker_label("M01 - Mezanin - depozit") == "M01 - Termostat"
    assert sticker_label("Baie demisol") == "Baie demisol - Termostat"
    assert sticker_label("D10 - Demisol sala mare", "") == "D10"


async def test_billing_routes(env, monkeypatch):
    _, portal, _, admin = env
    from portal.billing import GAS_ENTITY, UNITS, build_report
    from portal.ha import HAError

    daily = {GAS_ENTITY: {"2027-01-01": 100.0}, UNITS[0]["heat"]: {"2027-01-01": 30.0}, UNITS[1]["heat"]: {"2027-01-01": 10.0}}
    seen = []

    async def report(month=None):
        seen.append(month)
        return build_report(month or "2027-01", daily, {}, [], "2027-01")

    monkeypatch.setattr(portal, "billing_report", report)
    r = await admin.get("/api/billing?month=2027-01")
    data = await r.json()
    assert r.status == 200 and seen[-1] == "2027-01"
    assert data["units"][0]["gas_kwh"] == 75.0 and data["days"][0]["day"] == "2027-01-01"
    assert (await admin.get("/api/billing?month=ianuarie")).status == 400
    page = await admin.get("/billing")
    assert page.status == 200 and "__V__" not in await page.text()
    pdf = await admin.get("/billing/pdf?month=2027-01&unit=201")
    assert pdf.status == 200 and pdf.headers["Content-Type"] == "application/pdf"
    assert "incalzire-201-2027-01.pdf" in pdf.headers["Content-Disposition"]
    assert (await pdf.read()).startswith(b"%PDF")
    assert (await admin.get("/billing/pdf?month=2027-01")).status == 400
    assert (await admin.get("/billing/pdf?month=2027-01&unit=999")).status == 400

    async def down(month=None):
        raise HAError("closed", "offline")

    monkeypatch.setattr(portal, "billing_report", down)
    assert (await admin.get("/api/billing")).status == 503
