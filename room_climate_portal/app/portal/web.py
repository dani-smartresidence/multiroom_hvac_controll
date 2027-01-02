"""HTTP: the public guest server (port 8080) and the admin server (HA Ingress, 8099)."""
from __future__ import annotations

import asyncio
import re
import html
import io
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path

import segno
from aiohttp import web

from .apartments import ApartmentError
from .billing import UNIT_IDS
from .billing_pdf import build_unit_pdf
from .audit import ACTOR
from .core import Portal, RateLimited
from .holds import HoldError
from .ha import HAError
from .pins import PIN_RE, PinLocked
from .tokens import CodeError
from .topology import TopologyError, is_circuit_open, room_temperature

_LOGGER = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
# Manual heating errors, as the admin page shows them.
HOLD_ERRORS = {
    "bad_time": "Alege o oră validă.", "too_long": "Prea lung: încălzirea manuală are o limită de ore.",
    "end_before_start": "Ora de sfârșit trebuie să fie după ora de început.", "too_short": "Durata minimă este 5 minute.",
    "overlap": "Se suprapune cu o altă perioadă programată.", "too_many": "Sunt deja prea multe perioade programate.",
    "too_far": "Poți programa doar în următoarele 24 de ore.", "no_active": "Încălzirea manuală nu mai este pornită.",
    "not_found": "Perioada nu mai există.", "no_event": "Nu e niciun eveniment în desfășurare.",
    "not_paused": "Încălzirea nu mai este oprită.",
}


def _asset_version() -> str:
    """Hash of all static files: changes with every release, so browsers and the
    HA app never keep running an old script after an update."""
    import hashlib

    h = hashlib.sha1()
    for f in sorted(STATIC.rglob("*")):
        if f.is_file():
            h.update(f.name.encode())
            h.update(f.read_bytes())
    return h.hexdigest()[:10]


ASSET_V = _asset_version()
PORTAL_KEY = web.AppKey("portal", Portal)
TOPOLOGY_ERRORS = {
    "unknown_room": "Cameră necunoscută", "unknown_field": "Câmp necunoscut", "unknown_boiler": "Centrală necunoscută",
    "unknown_circuit": "Circuit necunoscut", "bad_category": "Tip de încălzire necunoscut",
    "bad_comfort": "Confortul trebuie să fie între 5 și 30 °C", "bad_valve": "Robinetul trebuie să fie un switch",
    "bad_temperature": "Senzorul trebuie să fie un sensor sau un climate",
}

GUEST_CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
INGRESS_IPS = {"172.30.32.2", "127.0.0.1", "::1"}


def _json(data, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, headers={"Cache-Control": "no-store"})


def _revalidate_static(request: web.Request, resp) -> None:
    if "/static/" in request.path:
        resp.headers["Cache-Control"] = "no-cache"


@web.middleware
async def guest_headers(request: web.Request, handler):
    resp = await handler(request)
    _revalidate_static(request, resp)
    resp.headers.setdefault("Content-Security-Policy", GUEST_CSP)
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    return resp


NAME_MAX = 40


def clean_name(value) -> str:
    """The person's name sent by the room page: printable, single spaces, at most NAME_MAX characters."""
    text = "".join(ch if ch.isprintable() else " " for ch in str(value or ""))
    return " ".join(text.split())[:NAME_MAX]


def client_ip(request: web.Request, portal: Portal) -> str:
    if portal.options.trust_proxy_headers:
        fwd = request.headers.get("X-Forwarded-For", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.remote or "unknown"


# --------------------------------------------------------------------------- guest
TOKEN_RE = r"[A-Za-z0-9_-]{4,64}"


def build_guest_app(portal: Portal) -> web.Application:
    """Guest server. Every path lives under options.base_path (default /camera), so a
    reverse proxy in front of HA can route https://ha.example.ro/camera/... here."""
    app = web.Application(middlewares=[guest_headers], client_max_size=4096)
    app[PORTAL_KEY] = portal
    routes = web.RouteTableDef()
    base = portal.options.base_path
    index_html = (STATIC / "guest" / "index.html").read_text(encoding="utf-8")
    cookie_path = (base or "") + "/"

    def page() -> web.Response:
        body = (
            index_html.replace("__DEFAULT_LANG__", portal.options.default_language)
            .replace("__BASE__", base)
            .replace("__V__", ASSET_V)
        )
        return web.Response(text=body, content_type="text/html", headers={"Cache-Control": "no-store"})

    def error(exc, payload: dict, **kw):
        return exc(text=json.dumps(payload, ensure_ascii=False), content_type="application/json", **kw)

    def resolve(request: web.Request) -> str:
        if not portal.ready:
            raise error(web.HTTPServiceUnavailable, {"error": "starting"}, headers={"Retry-After": "5"})
        room_id = portal.room_for_token(request.match_info["token"])
        if room_id is None:
            raise error(web.HTTPNotFound, {"error": "invalid_code", "help_text": portal.options.help_text})
        return room_id

    def cookie_name(room_id: str) -> str:
        return "rcp_" + portal.tokens.sign("cookie:" + room_id)[:12]

    def authorize(request: web.Request) -> str:
        room_id = resolve(request)
        if not portal.pins.session_valid(room_id, request.cookies.get(cookie_name(room_id))):
            room = portal.rooms[room_id]
            raise error(
                web.HTTPUnauthorized,
                {"error": "pin_required", "name": room.name, "subtitle": room.subtitle,
                 "default_language": portal.options.default_language, "help_text": portal.options.help_text},
            )
        return room_id

    def authorize_change(request: web.Request) -> str:
        room_id = authorize(request)
        if portal.view_only(room_id):
            raise error(web.HTTPForbidden, {"error": "view_only"})
        if portal.maintenance(room_id):
            raise error(web.HTTPForbidden, {"error": "maintenance"})
        return room_id

    def guest_actor(data: dict) -> None:
        """Every change from the room page carries the name of the person making it (mandatory)."""
        name = clean_name(data.get("name"))
        if len(name) < 2:
            raise error(web.HTTPBadRequest, {"error": "name_required"})
        ACTOR.set({"by": "guest", "name": name})

    def is_https(request: web.Request) -> bool:
        if request.secure:
            return True
        if portal.options.trust_proxy_headers:
            return request.headers.get("X-Forwarded-Proto", "").lower() == "https"
        return False

    @routes.get("/")
    async def root(_request):
        return page()

    @routes.get("/healthz")
    async def health(_request):
        return _json({"ok": True, "ha_connected": portal.ha.connected.is_set(), "rooms": len(portal.rooms)})

    if base:
        @routes.get(base)
        @routes.get(base + "/")
        async def base_root(_request):
            return page()

        @routes.get(base + "/healthz")
        async def base_health(request):
            return await health(request)

    @routes.get(base + "/{token:" + TOKEN_RE + "}")
    async def room_page(_request):
        return page()

    api = base + "/api/{token:" + TOKEN_RE + "}"

    @routes.get(api)
    async def room_state(request):
        return _json(portal.snapshot(authorize(request)))

    @routes.post(api + "/pin")
    async def pin(request):
        room_id = resolve(request)
        data = await _body(request)
        client = portal.tokens.client_id(client_ip(request, portal))
        try:
            ok, left = portal.pins.verify(room_id, str(data.get("pin", "")), client)
        except PinLocked as err:
            portal.audit.write(room=room_id, action="pin_locked", client=client)
            return _json({"error": "locked", "retry_after": err.retry_after}, 429)
        if not ok:
            portal.audit.write(room=room_id, action="pin_wrong", client=client)
            return _json({"error": "wrong_pin", "attempts_left": left}, 403)
        resp = _json({"ok": True})
        if portal.pins.enabled(room_id):
            resp.set_cookie(
                cookie_name(room_id), portal.pins.make_session(room_id),
                max_age=portal.pins.remember_s, path=cookie_path, httponly=True,
                samesite="Strict", secure=is_https(request),
            )
        return resp

    @routes.get(api + "/stream")
    async def room_stream(request):
        room_id = authorize(request)
        resp = web.StreamResponse(
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-store",
                "X-Accel-Buffering": "no",
            }
        )
        await resp.prepare(request)
        q = portal.watch(room_id)
        try:
            await resp.write(_sse({"type": "room", "room": portal.snapshot(room_id)}))
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=25)
                except asyncio.TimeoutError:
                    await resp.write(b": keepalive\n\n")
                    continue
                if msg.get("type") == "connection":
                    msg = {"type": "room", "room": portal.snapshot(room_id)}
                await resp.write(_sse(msg))
                if msg.get("type") in ("revoked", "reauth"):
                    break
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            portal.unwatch(room_id, q)
        return resp

    async def _body(request) -> dict:
        try:
            data = await request.json()
        except Exception:  # noqa: BLE001
            raise error(web.HTTPBadRequest, {"error": "bad_json"})
        if not isinstance(data, dict):
            raise error(web.HTTPBadRequest, {"error": "bad_json"})
        return data

    @routes.post(api + "/setpoint")
    async def setpoint(request):
        room_id = authorize_change(request)
        data = await _body(request)
        guest_actor(data)
        try:
            value = float(data.get("temperature"))
        except (TypeError, ValueError):
            return _json({"error": "bad_value"}, 400)
        if value != value or abs(value) > 100:  # NaN / absurd
            return _json({"error": "bad_value"}, 400)
        client = portal.tokens.client_id(client_ip(request, portal))
        try:
            applied = await portal.set_temperature(room_id, value, client)
        except RateLimited as err:
            return _json({"error": "rate_limited", "scope": str(err)}, 429)
        except HAError as err:
            _LOGGER.warning("set_temperature failed for %s: %s", room_id, err)
            return _json({"error": "ha_error", "message": err.message}, 502)
        return _json({"ok": True, "temperature": applied})

    @routes.post(api + "/mode")
    async def mode(request):
        room_id = authorize_change(request)
        data = await _body(request)
        guest_actor(data)
        client = portal.tokens.client_id(client_ip(request, portal))
        try:
            applied = await portal.set_mode(room_id, str(data.get("hvac_mode", "")), client)
        except PermissionError:
            return _json({"error": "not_allowed"}, 403)
        except ValueError:
            return _json({"error": "bad_value"}, 400)
        except RateLimited as err:
            return _json({"error": "rate_limited", "scope": str(err)}, 429)
        except HAError as err:
            return _json({"error": "ha_error", "message": err.message}, 502)
        return _json({"ok": True, "hvac_mode": applied})

    @routes.post(api + "/preset")
    async def guest_preset(request):
        room_id = authorize_change(request)
        data = await _body(request)
        guest_actor(data)
        client = portal.tokens.client_id(client_ip(request, portal))
        try:
            snap = await portal.guest_preset(room_id, str(data.get("preset", "")), client)
        except ValueError:
            return _json({"error": "bad_value"}, 400)
        except RateLimited as err:
            return _json({"error": "rate_limited", "scope": str(err)}, 429)
        except HAError as err:
            return _json({"error": "ha_error", "message": err.message}, 502)
        return _json({"ok": True, "room": snap})

    @routes.post(api + "/hold")
    async def hold(request):
        room_id = authorize_change(request)
        data = await _body(request)
        guest_actor(data)
        client = portal.tokens.client_id(client_ip(request, portal))
        try:
            snap = await portal.hold_action(room_id, data, client)
        except HoldError as err:
            return _json({"error": str(err) or "bad_value"}, 400)
        except (TypeError, ValueError):
            return _json({"error": "bad_value"}, 400)
        except RateLimited as err:
            return _json({"error": "rate_limited", "scope": str(err)}, 429)
        except HAError as err:
            _LOGGER.warning("manual heating failed for %s: %s", room_id, err)
            return _json({"error": "ha_error", "message": err.message}, 502)
        return _json({"ok": True, "room": snap})

    # ------------------------------------------------------------ apartments (residents)
    apt_html = (STATIC / "apartment" / "index.html").read_text(encoding="utf-8")

    def apt_page() -> web.Response:
        body = (apt_html.replace("__DEFAULT_LANG__", portal.options.default_language)
                .replace("__BASE__", base).replace("__V__", ASSET_V))
        return web.Response(text=body, content_type="text/html", headers={"Cache-Control": "no-store"})

    def apt_cookie(apt_id: str) -> str:
        return "rcpa_" + portal.apt_tokens.sign("cookie:" + apt_id)[:12]

    def apt_resolve(request: web.Request) -> str:
        if not portal.ready:
            raise error(web.HTTPServiceUnavailable, {"error": "starting"}, headers={"Retry-After": "5"})
        apt_id = portal.apt_for_token(request.match_info["token"])
        if apt_id is None:
            raise error(web.HTTPNotFound, {"error": "invalid_code", "help_text": portal.options.help_text})
        if (portal.apartments.get(apt_id) or {}).get("access") == "off":
            raise error(web.HTTPForbidden, {"error": "suspended", "name": portal.apartments.get(apt_id)["name"],
                                            "default_language": portal.options.default_language})
        return apt_id

    def apt_authorize(request: web.Request) -> str:
        apt_id = apt_resolve(request)
        if not portal.apt_pins.session_valid(apt_id, request.cookies.get(apt_cookie(apt_id))):
            raise error(web.HTTPUnauthorized, {"error": "pin_required", "name": portal.apartments.get(apt_id)["name"],
                                               "default_language": portal.options.default_language,
                                               "help_text": portal.options.help_text})
        return apt_id

    @routes.get(base + "/ap/{token:" + TOKEN_RE + "}")
    async def apartment_page(_request):
        return apt_page()

    apt_api = base + "/ap/api/{token:" + TOKEN_RE + "}"

    @routes.get(apt_api)
    async def apartment_state(request):
        return _json(portal.apt_snapshot(apt_authorize(request)))

    @routes.post(apt_api + "/pin")
    async def apartment_pin(request):
        apt_id = apt_resolve(request)
        data = await _body(request)
        client = portal.apt_tokens.client_id(client_ip(request, portal))
        try:
            ok, left = portal.apt_pins.verify(apt_id, str(data.get("pin", "")), client)
        except PinLocked as err:
            portal.audit.write(room="ap:" + apt_id, action="pin_locked", client=client)
            return _json({"error": "locked", "retry_after": err.retry_after}, 429)
        if not ok:
            portal.audit.write(room="ap:" + apt_id, action="pin_wrong", client=client)
            return _json({"error": "wrong_pin", "attempts_left": left}, 403)
        resp = _json({"ok": True})
        if portal.apt_pins.enabled(apt_id):
            resp.set_cookie(apt_cookie(apt_id), portal.apt_pins.make_session(apt_id), max_age=portal.apt_pins.remember_s,
                            path=cookie_path, httponly=True, samesite="Strict", secure=is_https(request))
        return resp

    @routes.get(apt_api + "/stream")
    async def apartment_stream(request):
        apt_id = apt_authorize(request)
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-store",
                                           "X-Accel-Buffering": "no"})
        await resp.prepare(request)
        key = "ap:" + apt_id
        q = portal.watch(key)
        try:
            await resp.write(_sse({"type": "apartment", "apartment": portal.apt_snapshot(apt_id)}))
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=25)
                except asyncio.TimeoutError:
                    await resp.write(b": keepalive\n\n")
                    continue
                if msg.get("type") == "connection":
                    msg = {"type": "apartment", "apartment": portal.apt_snapshot(apt_id)}
                if msg.get("type") == "room":
                    continue
                await resp.write(_sse(msg))
                if msg.get("type") in ("revoked", "reauth", "reload"):
                    break
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            portal.unwatch(key, q)
        return resp

    @routes.get(apt_api + "/history")
    async def apartment_history(request):
        apt_id = apt_authorize(request)
        try:
            return _json(await portal.apt_history(apt_id, request.query.get("start"), request.query.get("end")))
        except ApartmentError as err:
            return _json({"error": "invalid", "message": str(err)}, 400)
        except (HAError, asyncio.TimeoutError) as err:
            return _json({"error": "ha_error", "message": getattr(err, "message", "timeout")}, 502)

    @routes.get(apt_api + "/billing")
    async def apartment_billing(request):
        apt_id = apt_authorize(request)
        try:
            return _json(await portal.apt_billing(apt_id, request.query.get("month")))
        except PermissionError:
            return _json({"error": "hidden"}, 403)
        except ApartmentError as err:
            return _json({"error": "invalid", "message": str(err)}, 400)
        except (HAError, asyncio.TimeoutError) as err:
            return _json({"error": "ha_error", "message": getattr(err, "message", "timeout")}, 502)

    @routes.post(apt_api + "/action")
    async def apartment_action(request):
        apt_id = apt_authorize(request)
        if (portal.apartments.get(apt_id) or {}).get("access") == "view":
            return _json({"error": "view_only"}, 403)
        data = await _body(request)
        client = portal.apt_tokens.client_id(client_ip(request, portal))
        ACTOR.set({"by": "resident"})
        try:
            snap = await portal.apt_action(apt_id, data, client)
        except ApartmentError as err:
            return _json({"error": "invalid", "message": str(err)}, 400)
        except PermissionError:
            return _json({"error": "view_only"}, 403)
        except RateLimited as err:
            return _json({"error": "rate_limited", "scope": str(err)}, 429)
        except HAError as err:
            _LOGGER.warning("apartment %s: %s", apt_id, err)
            return _json({"error": "ha_error", "message": err.message}, 502)
        return _json({"ok": True, "apartment": snap})

    app.add_routes(routes)
    app.router.add_static(base + "/static/ap/", STATIC / "apartment", show_index=False)
    app.router.add_static(base + "/static/", STATIC / "guest", show_index=False)
    return app


def _sse(message: dict) -> bytes:
    return f"data: {json.dumps(message, ensure_ascii=False)}\n\n".encode()


# --------------------------------------------------------------------------- admin
@web.middleware
async def ingress_only(request: web.Request, handler):
    if os.environ.get("PORTAL_ADMIN_OPEN") != "1" and request.remote not in INGRESS_IPS:
        raise web.HTTPForbidden(text="Administrarea se deschide doar din Home Assistant.")
    # HA ingress names the logged-in user; changes from the admin page are logged with it.
    user = clean_name(request.headers.get("X-Remote-User-Display-Name") or request.headers.get("X-Remote-User-Name"))
    ACTOR.set({"by": "admin", "name": user or None})
    resp = await handler(request)
    _revalidate_static(request, resp)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    return resp


def sticker_label(name: str, caption: str = "Termostat") -> str:
    """The text under a printed QR code: the room's code (what comes before " - " in its name, e.g. "P01" from
    "P01 - Parter sala copii"; the whole name when it has none), then the caption: "P01 - Termostat"."""
    name = str(name or "").strip()
    m = re.match(r"(\S+?)\s*-\s", name)  # "P01 - …", "107- …"
    code = m.group(1) if m else name
    return f"{code} - {caption}" if caption else code


def sticker(url: str, name: str, caption: str = "Termostat") -> str:
    """A round 30 mm sticker: the QR code and its label (print.html)."""
    return (f'<div class="card"><div class="qr">{qr_svg(url, 8, border=1)}</div>'
            f'<div class="label">{html.escape(sticker_label(name, caption))}</div></div>')


def qr_svg(url: str, scale: int = 6, border: int = 4) -> str:
    buf = io.BytesIO()
    # omitsize: a viewBox instead of fixed width/height, so the code scales to whatever size the page gives it
    # (with a fixed size, the print sheet cut the code off and phones could not read it).
    # border=4 is the quiet zone scanners expect; the white background keeps it readable in dark mode.
    segno.make(url, error="m").save(
        buf, kind="svg", scale=scale, border=border, dark="#000", light="#fff", xmldecl=False, svgns=True, omitsize=True
    )
    return buf.getvalue().decode()


def build_admin_app(portal: Portal) -> web.Application:
    app = web.Application(middlewares=[ingress_only])
    app[PORTAL_KEY] = portal
    routes = web.RouteTableDef()

    def preheat_progress(rid: str, link) -> dict | None:
        """While the room's circuit preheats for its event: when it should reach the target (late / on time)."""
        d = portal.decisions.get(link.circuit) if link and link.circuit else None
        p = d.progress if d and d.reason in ("preheat", "preheat_warm") else None
        return p if p and p.get("room") == rid and p.get("status") in ("late", "on_track") else None

    def room_row(rid: str) -> dict:
        room = portal.rooms[rid]
        snap = portal.snapshot(rid)
        link = portal.topology.link(rid)
        boiler = portal.topology.boiler(link.boiler) if link else None
        timed = [e for e in snap["events"] if not e["all_day"]]
        room_temp = room_temperature(link, portal.states) if link else None
        return {
            **room.as_dict(),
            "url": portal.room_url(rid),
            "generation": portal.tokens.generation(rid),
            "current": snap["climate"]["current"],
            "target": snap["climate"]["target"],
            "hvac_mode": snap["climate"]["hvac_mode"],
            "hvac_modes": snap["climate"]["hvac_modes"],
            "preset_mode": snap["climate"]["preset_mode"],
            "preset_modes": snap["climate"]["preset_modes"],
            "hvac_action": snap["climate"]["hvac_action"],
            "heating_on": snap["climate"]["heating_on"],
            "action_known": snap["climate"]["action_known"],
            "available": snap["climate"]["available"],
            "set_min": snap["climate"]["min"],
            "set_max": snap["climate"]["max"],
            "entity_min": (portal.states.get(room.climate or "") or {}).get("attributes", {}).get("min_temp"),
            "entity_max": (portal.states.get(room.climate or "") or {}).get("attributes", {}).get("max_temp"),
            "step": snap["climate"]["step"],
            "lead_minutes": snap["lead_minutes"],
            "lead_source": portal.lead_source(room),
            "print_caption": portal.print_caption(rid),
            "own_caption": portal.has_own_caption(rid),
            "default_lead_minutes": portal.default_lead_minutes(),
            "next_event": timed[0] if timed else None,
            "event_now": snap["event_now"],
            "pause": snap["pause"],
            "heat_cause": snap["heat_cause"],
            "linked": portal.linked_view(rid),
            "maintenance": snap["maintenance"],
            "preheat_progress": preheat_progress(rid, link),
            "events": timed[:5],
            "open_pages": portal.watcher_count(rid),
            "pin_enabled": portal.pins.enabled(rid),
            "view_only": portal.view_only(rid),
            "custom_code": portal.tokens.is_custom(rid),
            "code_kind": portal.tokens.kind(rid),
            "readable_codes": portal.tokens.readable,
            "hold": next((h for h in snap["holds"] if h["active"]), None),
            "planned": len([h for h in snap["holds"] if not h["active"]]),
            "holds": snap["holds"],
            "hold_default_minutes": snap["hold_default_minutes"],
            "hold_max_hours": snap["hold_max_hours"],
            "default_target_temp": portal.options.default_target_temp,
            "default": portal.defaults.get(rid),
            "maintain_temp": portal.maintain_temp(rid),
            "room_temp": room_temp,
            "frost_temp": portal.options.frost_temp,
            "below_frost": bool(link and link.category != "none" and room_temp is not None and room_temp < portal.options.frost_temp),
            "circuit": link.circuit if link else None,
            # In thermostats mode the circuit is always on: what heats the room is its thermostat.
            "circuit_on": portal.thermostat_heats(rid) if portal.thermostat_mode(rid)
                          else bool(link and link.circuit and is_circuit_open(portal.states.get(link.circuit))),
            "category": link.category if link else None,
            "boiler_name": boiler.name if boiler else None,
            "fallback": portal.options.hold_end_action,
            "manual_end": portal.options.manual_end,
            "eco_preset": portal.options.guest_preset_eco,
            "setback_temp": portal.options.setback_temp,
        }

    def get_room(request) -> str:
        rid = request.match_info["room_id"]
        if rid not in portal.rooms:
            raise web.HTTPNotFound()
        return rid

    @routes.get("/")
    async def index(_request):
        body = (STATIC / "admin" / "index.html").read_text(encoding="utf-8").replace("__V__", ASSET_V)
        return web.Response(text=body, content_type="text/html", headers={"Cache-Control": "no-store"})

    @routes.get("/api/status")
    async def status(_request):
        return _json(
            {
                "ha_connected": portal.ha.connected.is_set(),
                "ready": portal.ready,
                "public_url": portal.options.public_url,
                "time_zone": str(portal.tz),
                "room_label": portal.options.room_label,
            }
        )

    @routes.get("/api/rooms")
    async def rooms(_request):
        return _json([room_row(rid) for rid in portal.rooms])

    @routes.post("/api/rooms/{room_id}/rotate")
    async def rotate(request):
        rid = get_room(request)
        portal.tokens.rotate(rid)
        portal.audit.write(room=rid, action="rotate_token", client="admin")
        # Close pages opened with the old code.
        portal.broadcast(rid, {"type": "revoked"})
        return _json(room_row(rid))

    async def read_pin(request) -> str | None:
        try:
            data = await request.json()
        except Exception:  # noqa: BLE001
            raise web.HTTPBadRequest(text="Cerere invalidă")
        pin = data.get("pin") if isinstance(data, dict) else None
        if pin in (None, ""):
            return None
        pin = str(pin)
        if not PIN_RE.match(pin):
            raise web.HTTPBadRequest(text=json.dumps({"error": "PIN-ul trebuie să aibă între 4 și 8 cifre"}), content_type="application/json")
        return pin

    @routes.post("/api/rooms/{room_id}/code")
    async def set_code(request):
        rid = get_room(request)
        try:
            data = await request.json()
        except Exception:  # noqa: BLE001
            raise web.HTTPBadRequest(text="Cerere invalidă")
        code = data.get("code") if isinstance(data, dict) else None
        try:
            portal.tokens.set_custom(rid, code or None, portal.rooms.keys())
        except CodeError as err:
            return _json({"error": str(err)}, 400)
        portal.audit.write(room=rid, action="code_custom" if code else "rotate_token", client="admin")
        portal.broadcast(rid, {"type": "revoked"})
        return _json(room_row(rid))

    @routes.post("/api/rooms/{room_id}/readable")
    async def set_readable(request):
        rid = get_room(request)
        room = portal.rooms[rid]
        portal.tokens.use_readable(rid, room.subtitle, room.name)
        portal.audit.write(room=rid, action="code_readable", client="admin")
        portal.broadcast(rid, {"type": "revoked"})
        return _json(room_row(rid))

    async def admin_body(request) -> dict:
        try:
            data = await request.json()
        except Exception:  # noqa: BLE001
            data = None
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text=json.dumps({"error": "Cerere invalidă"}), content_type="application/json")
        return data

    @routes.post("/api/rooms/{room_id}/temperature")
    async def admin_temperature(request):
        rid = get_room(request)
        data = await admin_body(request)
        try:
            value = float(data.get("temperature"))
            if value != value or abs(value) > 100:
                raise ValueError
        except (TypeError, ValueError):
            return _json({"error": "Nu e o temperatură"}, 400)
        try:
            await portal.set_temperature(rid, value, "admin", admin=True)
        except HAError as err:
            return _json({"error": f"Home Assistant: {err.message}"}, 502)
        await asyncio.sleep(0.3)  # let HA's state change arrive
        return _json(room_row(rid))

    @routes.post("/api/rooms/{room_id}/mode")
    async def admin_mode(request):
        rid = get_room(request)
        data = await admin_body(request)
        try:
            await portal.set_mode(rid, str(data.get("hvac_mode", "")), "admin", admin=True)
        except PermissionError:
            return _json({"error": "Camera nu are termostat"}, 400)
        except ValueError:
            return _json({"error": "Termostatul nu are acest mod"}, 400)
        except HAError as err:
            return _json({"error": f"Home Assistant: {err.message}"}, 502)
        await asyncio.sleep(0.3)
        return _json(room_row(rid))

    @routes.post("/api/rooms/{room_id}/preset")
    async def admin_preset(request):
        rid = get_room(request)
        data = await admin_body(request)
        try:
            await portal.set_preset(rid, str(data.get("preset_mode", "")), "admin")
        except PermissionError:
            return _json({"error": "Camera nu are termostat"}, 400)
        except ValueError:
            return _json({"error": "Termostatul nu are acest preset"}, 400)
        except HAError as err:
            return _json({"error": f"Home Assistant: {err.message}"}, 502)
        await asyncio.sleep(0.3)
        return _json(room_row(rid))

    @routes.post("/api/rooms/{room_id}/hold")
    async def admin_hold(request):
        rid = get_room(request)
        data = await admin_body(request)
        try:
            await portal.hold_action(rid, data, "admin", admin=True)
        except HoldError as err:
            return _json({"error": HOLD_ERRORS.get(str(err), "Nu s-a putut salva.")}, 400)
        except (TypeError, ValueError, KeyError):
            return _json({"error": "Valoare invalidă"}, 400)
        except HAError as err:
            return _json({"error": f"Home Assistant: {err.message}"}, 502)
        await asyncio.sleep(0.3)
        return _json(room_row(rid))

    @routes.post("/api/rooms/{room_id}/linked")
    async def linked_rule(request):
        rid = get_room(request)
        data = await admin_body(request)
        rooms = data.get("rooms") or []
        if not isinstance(rooms, list):
            return _json({"error": "Lista de camere e invalidă"}, 400)
        portal.set_linked_rule(rid, str(data.get("match") or ""), [str(r) for r in rooms])
        return _json(room_row(rid))

    @routes.post("/api/rooms/{room_id}/linked/event")
    async def linked_event(request):
        rid = get_room(request)
        data = await admin_body(request)
        rooms = data.get("rooms")
        if rooms is not None and not isinstance(rooms, list):
            return _json({"error": "Lista de camere e invalidă"}, 400)
        try:
            portal.set_linked_event(rid, str(data.get("start") or ""), None if rooms is None else [str(r) for r in rooms])
        except KeyError:
            return _json({"error": "Evenimentul nu mai e în calendar"}, 404)
        return _json(room_row(rid))

    @routes.post("/api/rooms/{room_id}/lead_time")
    async def admin_lead_time(request):
        rid = get_room(request)
        data = await admin_body(request)
        try:
            minutes = parse_minutes(data.get("lead_minutes"))
        except ValueError:
            return _json({"error": "Preîncălzirea trebuie să fie un număr întreg de minute"}, 400)
        try:
            await portal.set_lead_minutes(rid, minutes)
        except ValueError:
            return _json({"error": "Preîncălzirea trebuie să fie între 0 și 600 de minute"}, 400)
        return _json(room_row(rid))

    @routes.post("/api/lead_time_all")
    async def admin_lead_time_all(request):
        data = await admin_body(request)
        try:
            minutes = parse_minutes(data.get("lead_minutes"))
        except ValueError:
            return _json({"error": "Preîncălzirea trebuie să fie un număr întreg de minute"}, 400)
        try:
            await portal.set_lead_minutes_all(minutes)
        except ValueError:
            return _json({"error": "Preîncălzirea trebuie să fie între 0 și 600 de minute"}, 400)
        return _json([room_row(rid) for rid in portal.rooms])

    def parse_minutes(value) -> int | None:
        """None / "" -> None (reset); else a whole number of minutes, or ValueError."""
        if value in (None, ""):
            return None
        if isinstance(value, bool):
            raise ValueError
        try:
            f = float(value)
            if f != f or f != int(f):
                raise ValueError
            return int(f)
        except (TypeError, OverflowError):
            raise ValueError

    @routes.post("/api/rooms/{room_id}/maintain")
    async def admin_maintain(request):
        rid = get_room(request)
        data = await admin_body(request)
        value = data.get("temperature")
        try:
            portal.set_maintain_temp(rid, None if value in (None, "") else float(value))
        except (TypeError, ValueError):
            return _json({"error": "Temperatura între întâlniri trebuie să fie între 5 și 25 °C"}, 400)
        if value not in (None, ""):
            await portal.apply_eco_now(rid)
        return _json(room_row(rid))

    @routes.post("/api/rooms/{room_id}/caption")
    async def admin_caption(request):
        rid = get_room(request)
        data = await admin_body(request)
        try:
            portal.set_print_caption(rid, data.get("caption"))
        except ValueError:
            return _json({"error": "Folosește cel mult 80 de caractere"}, 400)
        return _json(room_row(rid))

    @routes.post("/api/caption_all")
    async def admin_caption_all(request):
        data = await admin_body(request)
        try:
            portal.set_print_caption_all(data.get("caption"))
        except ValueError:
            return _json({"error": "Folosește cel mult 80 de caractere"}, 400)
        return _json([room_row(rid) for rid in portal.rooms])

    @routes.post("/api/rooms/{room_id}/pin")
    async def set_pin(request):
        rid = get_room(request)
        portal.set_pin(rid, await read_pin(request))
        return _json(room_row(rid))

    @routes.post("/api/rooms/{room_id}/view_only")
    async def set_view_only(request):
        rid = get_room(request)
        data = await admin_body(request)
        portal.set_view_only(rid, bool(data.get("view_only")))
        return _json(room_row(rid))

    @routes.post("/api/view_only_all")
    async def set_view_only_all(request):
        data = await admin_body(request)
        for rid in portal.rooms:
            portal.set_view_only(rid, bool(data.get("view_only")))
        return _json({"ok": True})

    @routes.post("/api/pin_all")
    async def set_pin_all(request):
        pin = await read_pin(request)
        for rid in portal.rooms:
            portal.set_pin(rid, pin)
        return _json([room_row(rid) for rid in portal.rooms])

    @routes.post("/api/reload")
    async def reload(_request):
        await portal.rediscover()
        await portal.refresh_all_schedules()
        return _json([room_row(rid) for rid in portal.rooms])

    @routes.get("/api/audit")
    async def audit(request):
        limit = min(int(request.query.get("limit", "200")), 2000)
        return _json(portal.audit.tail(limit, request.query.get("room")))

    @routes.get("/api/plant")
    async def plant(_request):
        return _json(portal.plant())

    @routes.post("/api/plant/rooms/{room_id}")
    async def plant_room(request):
        rid = get_room(request)
        data = await admin_body(request)
        try:
            portal.update_link(rid, data)
        except TopologyError as err:
            code = str(err).split(":")[0]
            return _json({"error": TOPOLOGY_ERRORS.get(code, str(err))}, 400)
        return _json(portal.plant())

    @routes.get("/api/control")
    async def control(_request):
        return _json(portal.control_view())

    @routes.post("/api/control/boilers/{boiler_id}")
    async def control_boiler(request):
        data = await admin_body(request)
        takeover = data.get("takeover")
        if takeover is not None and not isinstance(takeover, list):
            return _json({"error": "Lista de preluare trebuie să conțină automatizări"}, 400)
        try:
            message = data.get("message")
            await portal.set_boiler_control(request.match_info["boiler_id"], data.get("mode"), takeover,
                                            message=None if message is None else str(message))
        except KeyError:
            raise web.HTTPNotFound()
        except ValueError as err:
            return _json({"error": str(err)}, 400)
        except HAError as err:
            return _json({"error": f"Home Assistant: {err.message}"}, 502)
        return _json(portal.control_view())

    @routes.post("/api/control/experiments/{circuit}")
    async def experiment(request):
        data = await admin_body(request)
        circuit = request.match_info["circuit"]
        if data.get("cancel"):
            portal.cancel_experiment(circuit)
            return _json(portal.control_view())
        try:
            portal.schedule_experiment(circuit, data)
        except KeyError:
            raise web.HTTPNotFound()
        except ValueError as err:
            return _json({"error": str(err)}, 400)
        return _json(portal.control_view())

    @routes.post("/api/lead_mode")
    async def lead_mode(request):
        data = await admin_body(request)
        try:
            await portal.set_lead_mode(str(data.get("mode", "")))
        except ValueError:
            return _json({"error": "Alege timpul fix sau ora estimată"}, 400)
        return _json(portal.estimates())

    @routes.get("/api/estimates")
    async def estimates(_request):
        return _json(portal.estimates())

    @routes.get("/api/estimates/history")
    async def estimates_history(request):
        try:
            limit = max(1, min(int(request.query.get("limit", "100")), 1000))
        except ValueError:
            limit = 100
        return _json(await asyncio.to_thread(portal.datalog.estimates, limit))

    @routes.post("/api/plant/boilers/{boiler_id}")
    async def plant_boiler(request):
        data = await admin_body(request)
        floors = data.get("floors")
        known = {f["id"] for f in portal.floors}
        if not isinstance(floors, list) or any(f not in known for f in floors):
            return _json({"error": "Alege etaje din Home Assistant"}, 400)
        try:
            portal.update_boiler_floors(request.match_info["boiler_id"], floors)
        except TopologyError:
            raise web.HTTPNotFound()
        return _json(portal.plant())

    @routes.get("/api/sessions")
    async def sessions(request):
        try:
            limit = max(1, min(int(request.query.get("limit", "200")), 2000))
        except ValueError:
            limit = 200
        rows = await asyncio.to_thread(
            portal.datalog.sessions, limit, request.query.get("circuit") or None, request.query.get("room") or None
        )
        return _json(rows)

    @routes.post("/api/sessions/{session_id}/note")
    async def session_note(request):
        try:
            sid = int(request.match_info["session_id"])
        except ValueError:
            raise web.HTTPNotFound()
        data = await admin_body(request)
        note = str(data.get("note") or "").strip()[:200]
        if not await asyncio.to_thread(portal.datalog.set_note, sid, note):
            raise web.HTTPNotFound()
        portal.audit.write(action="session_note", client="admin", session=sid, note=note)
        return _json({"id": sid, "note": note or None})

    @routes.get("/api/samples")
    async def samples(request):
        key = request.query.get("key")
        if not key:
            return _json(await asyncio.to_thread(portal.datalog.keys))
        now = time.time()
        try:
            start = float(request.query.get("from", now - 86400))
            end = float(request.query.get("to", now))
        except ValueError:
            return _json({"error": "from/to trebuie să fie secunde epoch"}, 400)
        return _json(await asyncio.to_thread(portal.datalog.series, key, start, end))

    # ------------------------------------------------------------ apartments (admin)
    def get_apt(request) -> str:
        apt_id = request.match_info["apt_id"]
        if portal.apartments.get(apt_id) is None:
            raise web.HTTPNotFound()
        return apt_id

    def entity_choices(domain: str, unit: bool = False) -> list[dict]:
        out = []
        for eid, st in portal.states.items():
            if eid.startswith(domain + "."):
                attrs = st.get("attributes") or {}
                if unit and not attrs.get("unit_of_measurement"):
                    continue
                out.append({"entity_id": eid, "name": attrs.get("friendly_name") or eid,
                            "unit": attrs.get("unit_of_measurement") or ""})
        return sorted(out, key=lambda x: x["name"].lower())

    @routes.get("/api/apartments")
    async def apartments(_request):
        return _json({"apartments": portal.apt_list(), "climates": entity_choices("climate"),
                      "sensors": entity_choices("sensor", unit=True)})

    @routes.post("/api/apartments")
    async def apartment_add(request):
        data = await admin_body(request)
        try:
            apt_id = await portal.apt_create(str(data.get("name", "")), str(data.get("climate", "")), str(data.get("tuya_id") or ""))
        except ApartmentError as err:
            return _json({"error": str(err)}, 400)
        return _json(portal.apt_snapshot(apt_id, admin=True))

    @routes.post("/api/apartments/{apt_id}/settings")
    async def apartment_settings(request):
        apt_id = get_apt(request)
        data = await admin_body(request)
        try:
            return _json(await portal.apt_settings(apt_id, data))
        except ApartmentError as err:
            return _json({"error": str(err)}, 400)
        except HAError as err:
            return _json({"error": f"Home Assistant: {err.message}"}, 502)

    @routes.get("/api/apartments/{apt_id}/history")
    async def apartment_admin_history(request):
        apt_id = get_apt(request)
        try:
            return _json(await portal.apt_history(apt_id, request.query.get("start"), request.query.get("end")))
        except ApartmentError as err:
            return _json({"error": str(err)}, 400)
        except (HAError, asyncio.TimeoutError) as err:
            return _json({"error": f"Home Assistant: {getattr(err, 'message', 'nu răspunde')}"}, 502)

    @routes.post("/api/apartments/{apt_id}/action")
    async def apartment_admin_action(request):
        apt_id = get_apt(request)
        data = await admin_body(request)
        try:
            return _json(await portal.apt_action(apt_id, data, "admin", admin=True))
        except ApartmentError as err:
            return _json({"error": str(err)}, 400)
        except HAError as err:
            return _json({"error": f"Home Assistant: {err.message}"}, 502)

    @routes.post("/api/apartments/{apt_id}/pin")
    async def apartment_set_pin(request):
        apt_id = get_apt(request)
        data = await admin_body(request)
        pin = data.get("pin")
        pin = None if pin in (None, "") else str(pin)
        if pin is not None and not PIN_RE.match(pin):
            return _json({"error": "PIN-ul trebuie să aibă între 4 și 8 cifre."}, 400)
        portal.apt_set_pin(apt_id, pin)
        return _json(portal.apt_snapshot(apt_id, admin=True))

    @routes.post("/api/apartments/{apt_id}/code")
    async def apartment_code(request):
        apt_id = get_apt(request)
        data = await admin_body(request)
        try:
            portal.apt_rotate(apt_id, code=(data.get("code") or None), readable=bool(data.get("readable")))
        except CodeError as err:
            return _json({"error": str(err)}, 400)
        return _json(portal.apt_snapshot(apt_id, admin=True))

    @routes.post("/api/apartments/{apt_id}/delete")
    async def apartment_delete(request):
        portal.apt_delete(get_apt(request))
        return _json({"ok": True})

    @routes.get("/qr/ap/{apt_id}.svg")
    async def apartment_qr(request):
        return web.Response(text=qr_svg(portal.apt_url(get_apt(request))), content_type="image/svg+xml")

    @routes.get("/print-ap")
    async def apartment_print(request):
        wanted = [a for a in (request.query.get("ids") or "").split(",") if portal.apartments.get(a)]
        cards = []
        for apt_id in wanted or portal.apartments.ids():
            cards.append(sticker(portal.apt_url(apt_id), portal.apartments.get(apt_id)["name"]))
        page = (STATIC / "admin" / "print.html").read_text(encoding="utf-8").replace("__CARDS__", "\n".join(cards))
        return web.Response(text=page, content_type="text/html")

    @routes.get("/qr/{room_id}.svg")
    async def qr(request):
        rid = get_room(request)
        return web.Response(text=qr_svg(portal.room_url(rid)), content_type="image/svg+xml")

    @routes.get("/print")
    async def print_sheet(request):
        wanted = [r for r in (request.query.get("room") or request.query.get("rooms") or "").split(",") if r in portal.rooms]
        ids = wanted or sorted(portal.rooms, key=lambda r: (portal.rooms[r].subtitle, portal.rooms[r].name))
        cards = []
        for rid in ids:
            cards.append(sticker(portal.room_url(rid), portal.rooms[rid].name, portal.print_caption(rid)))
        page = (STATIC / "admin" / "print.html").read_text(encoding="utf-8").replace("__CARDS__", "\n".join(cards))
        return web.Response(text=page, content_type="text/html")

    # ------------------------------------------------------------ billing (admin)
    def billing_month(request) -> str:
        month = request.query.get("month") or datetime.now(portal.tz).strftime("%Y-%m")
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
            raise web.HTTPBadRequest(text="month must be YYYY-MM")
        return month

    async def billing_report(request) -> dict:
        try:
            return await portal.billing_report(billing_month(request))
        except HAError as err:
            raise web.HTTPServiceUnavailable(text=f"Home Assistant: {err}") from err

    @routes.get("/api/billing")
    async def billing_api(request):
        return _json(await billing_report(request))

    @routes.get("/billing")
    async def billing_page(request):
        page = (STATIC / "admin" / "billing.html").read_text(encoding="utf-8").replace("__V__", ASSET_V)
        return web.Response(text=page, content_type="text/html", headers={"Cache-Control": "no-cache"})

    @routes.get("/billing/pdf")
    async def billing_pdf(request):
        unit_id = request.query.get("unit") or ""
        if unit_id not in UNIT_IDS:
            raise web.HTTPBadRequest(text="unit must be one of " + ", ".join(UNIT_IDS))
        report = await billing_report(request)
        data = build_unit_pdf(report, unit_id, datetime.now(portal.tz))
        name = f"incalzire-{unit_id}-{report['month']}.pdf"
        return web.Response(body=data, content_type="application/pdf",
                            headers={"Content-Disposition": f'attachment; filename="{name}"'})

    app.add_routes(routes)

    async def history_file(request):  # the history chart (script and styles), shared with the residents' page
        return web.FileResponse(STATIC / "apartment" / request.match_info["name"], headers={"Cache-Control": "no-cache"})

    app.router.add_get("/static/{name:history\\.(?:js|css)}", history_file)

    app.router.add_static("/static/", STATIC / "admin", show_index=False)
    return app
