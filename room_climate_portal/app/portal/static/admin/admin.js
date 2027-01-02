(function () {
  "use strict";
  function $(s) { return document.querySelector(s); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function num(v) { return v == null ? "–" : Number(v).toFixed(1).replace(".", ","); }
  var TZ;
  function time(iso) { return new Date(iso).toLocaleString("ro-RO", { weekday: "short", hour: "2-digit", minute: "2-digit", timeZone: TZ }); }
  function hm(iso) { return new Date(iso).toLocaleTimeString("ro-RO", { hour: "2-digit", minute: "2-digit", timeZone: TZ }); }
  function dayKey(d) { return new Date(d).toLocaleDateString("ro-RO", { timeZone: TZ }); }
  // "azi 08:10", "mâine 07:40", "dum. 10:00"
  function when2(iso) {
    var d = new Date(iso), now = Date.now();
    if (dayKey(d) === dayKey(now)) return "azi " + hm(iso);
    if (dayKey(d) === dayKey(now + DAY)) return "mâine " + hm(iso);
    return time(iso);
  }
  function cap(s) { s = String(s || ""); return s.charAt(0).toUpperCase() + s.slice(1); }
  function wide() { return window.matchMedia("(min-width: 901px)").matches; }

  // ------------------------------------------------------------ what each room is doing
  var DAY = 86400000;
  var FLAME = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2c2 4 6 6 6 11a6 6 0 0 1-12 0c0-3 2-5 3-7 1 2 2 3 3 3 0-3-1-5 0-7z" fill="currentColor"/></svg>';
  var ICON = {
    heat: FLAME,
    pre: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="2"/><path d="M12 7v5l3 2" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
    idle: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 12h12" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"/></svg>',
    off: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 7l10 10M17 7 7 17" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>',
    issue: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 2 21h20L12 3z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><path d="M12 10v5M12 18h.01" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>'
  };
  var LOCK = '<svg viewBox="0 0 24 24" role="img" aria-label="Cu PIN"><title>Cu PIN</title><rect x="5" y="11" width="14" height="10" rx="2" fill="none" stroke="currentColor" stroke-width="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4" fill="none" stroke="currentColor" stroke-width="2"/></svg>';
  var EYE = '<svg viewBox="0 0 24 24" role="img" aria-label="Doar vizualizare"><title>Doar vizualizare</title><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="12" r="3" fill="none" stroke="currentColor" stroke-width="2"/></svg>';
  var CHEV = '<svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 6 6 6-6 6" fill="none" stroke="currentColor" stroke-width="2"/></svg>';

  // The temperature the heating decides on: the room's linked sensor, else its thermostat's reading.
  function cur(r) { return r.room_temp != null ? r.room_temp : r.current; }
  function frostText(r) { return "Sub antiîngheț: " + num(cur(r)) + " °C (pragul e " + num(r.frost_temp) + " °C)"; }
  function isHeating(r) { return !!(r.available && r.hvac_mode !== "off" && r.heating_on); }
  // The room's events that still matter: a missing room calendar is not a problem when the room has no events anyway.
  function roomIssues(r) {
    return (r.issues || []).filter(function (i) { return !(String(i).indexOf("missing_climate") === 0 && r.circuit); });
  }
  function eventWindow(ev, now) {
    if (!ev) return null;
    var pre = new Date(ev.precondition_start || ev.start).getTime(), start = new Date(ev.start).getTime(), end = new Date(ev.end).getTime();
    if (now >= start && now < end) return "during";
    if (now >= pre && now < start) return "preheat";
    if (pre > now && pre - now < DAY) return "soon";
    return null;
  }
  // One status per room: kind (heat, pre, idle, off, issue) and a short sentence.
  function state(r) {
    var now = Date.now(), ev = r.next_event, win = eventWindow(ev, now);
    var heating = isHeating(r) || !!r.circuit_on;
    if (r.category === "none") return { k: "off", text: "Nu se încălzește" };
    if (r.maintenance) return { k: "off", text: "Centrală blocată · mentenanță" };
    if (r.below_frost) return { k: "issue", text: frostText(r), frost: true };
    if (r.hold) return { k: "heat", text: (r.hold.kind === "planned" ? "Perioadă planificată" : "Încălzire manuală") + " până la " + hm(r.hold.end) + (r.hold.name ? " · " + r.hold.name : "") };
    if (r.pause) return { k: "idle", text: "Încălzire oprită până la " + hm(r.pause.until) + " · " + r.pause.summary };
    var pp = r.preheat_progress;
    if (pp) {
      var pev = (r.events || []).filter(function (e) { return new Date(e.start).getTime() / 1000 === pp.event_start; })[0] || ev;
      return { k: "heat", text: "Preîncălzește" + (pev ? " pentru " + pev.summary + " (" + hm(pev.start) + ")" : ""), prog: progText(pp), short: (pp.status === "late" ? "întârzie, la țintă ~" : "la țintă ~") + hm(new Date(pp.arrival * 1000).toISOString()), late: pp.status === "late" };
    }
    if (win === "during") return { k: heating ? "heat" : "idle", text: (heating ? "Încălzește · " : "La temperatură · ") + "eveniment acum: " + ev.summary };
    if (win === "preheat") return { k: "heat", text: "Preîncălzește pentru " + ev.summary + " (" + hm(ev.start) + ")" };
    if (heating) return { k: "heat", text: r.circuit_on && !isHeating(r) ? "Circuitul încălzește" : "Încălzește" };
    var issues = roomIssues(r);
    if (issues.length) return { k: "issue", text: cap(issueText(issues[0])) };
    if (r.climate && !r.available) return { k: "issue", text: "Termostat indisponibil" };
    if (cur(r) == null && r.circuit) return { k: "issue", text: "Fără temperatură în cameră" };
    if (win === "soon") return { k: "pre", text: "Pornește " + when2(ev.precondition_start) };
    return { k: "idle", text: r.maintain_temp != null ? "Așteaptă · Eco " + num(r.maintain_temp) + " °C" : "Așteaptă" };
  }
  // Preheat projection from the controller: when the room should reach the event's target.
  function progText(p) {
    var at = hm(new Date(p.arrival * 1000).toISOString());
    return p.status === "late" ? "întârzie: ajunge la țintă pe la " + at : "la timp, ajunge la țintă pe la " + at;
  }
  // The temperature the room is heading to now.
  function aim(r) {
    if (r.climate && r.available && r.hvac_mode !== "off" && r.target != null) return r.target;
    var win = eventWindow(r.next_event, Date.now());
    if (win === "during" || win === "preheat") return r.next_event.target;
    return r.maintain_temp;
  }
  function bar(r) {
    var t = aim(r);
    if (cur(r) == null || t == null) return 0;
    return Math.max(4, Math.min(100, Math.round(100 - (t - cur(r)) * 20)));
  }

  // ------------------------------------------------------------ search / filter
  var ROOMS = [], FILTER = "all", FLOOR = "", ORDER = "events", SEL = null;
  var LOGS = [], PLANT_AT = 0;
  try {
    FILTER = sessionStorage.getItem("rcp-admin-filter") || "all";
    ORDER = sessionStorage.getItem("rcp-admin-order") || "events";
    FLOOR = sessionStorage.getItem("rcp-admin-floor") || "";
    SEL = sessionStorage.getItem("rcp-admin-room") || null;
    $("#q").value = sessionStorage.getItem("rcp-admin-q") || "";
  } catch (e) { /* ignore */ }
  function remember(k, v) { try { if (v == null || v === "") sessionStorage.removeItem(k); else sessionStorage.setItem(k, v); } catch (e) { /* ignore */ } }
  function fold(s) { return String(s == null ? "" : s).normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase(); }
  function haystack(r) {
    return fold([r.name, r.subtitle, r.id, r.climate, r.calendar, r.url, r.boiler_name, state(r).text,
      (r.events || []).map(function (e) { return e.summary; }).join(" ")].join(" "));
  }
  var TESTS = {
    all: function () { return true; },
    heating: function (r) { return state(r).k === "heat"; },
    soon: function (r) { return state(r).k === "pre"; },
    issues: function (r) { return state(r).k === "issue"; },
    manual: function (r) { return !!r.hold || r.planned > 0; },
    pin: function (r) { return r.pin_enabled; },
    nopin: function (r) { return !r.pin_enabled; },
    viewonly: function (r) { return !!r.view_only; }
  };
  function floorOf(r) { return r.subtitle || "Fără etaj"; }
  function matches(r, words) {
    if (!TESTS[FILTER](r)) return false;
    if (FLOOR && floorOf(r) !== FLOOR) return false;
    var h = haystack(r);
    return words.every(function (w) { return h.indexOf(w) !== -1; });
  }

  // When the room's next event starts warming it (its preheat, else its start); ongoing events come first.
  function eventKey(r) { return new Date(r.next_event.precondition_start || r.next_event.start).getTime(); }

  // ``withFloor``: the row sits outside its floor's group, so it names the floor itself.
  function rowHtml(r, withFloor) {
    var st = state(r), ev = r.next_event, t = aim(r);
    var flags = (r.pin_enabled ? LOCK : "") + (r.view_only ? EYE : "");
    var evText = ev ? time(ev.start) + " · " + ev.summary : "niciun eveniment";
    var preText = ev && ev.precondition_start ? "preîncălzire de la " + when2(ev.precondition_start) : "";
    return '<div class="rrow k-' + st.k + (r.id === SEL ? " sel" : "") + '" role="listitem" data-key="' + esc(r.id) + '">' +
      '<button type="button" class="rbtn" data-open="' + esc(r.id) + '"' + (r.id === SEL ? ' aria-current="true"' : "") + ">" +
      '<span class="ricon">' + ICON[st.k] + "</span>" +
      '<span class="rmain"><b class="rname">' + esc(r.name) +
        (withFloor ? ' <small class="rfloor">' + esc(floorOf(r)) + "</small>" : "") + '</b><span class="rstate">' + (st.prog ? '<span class="' + (st.late ? "late" : "good") + '">' + esc(st.short) + "</span> · " : "") + esc(st.text) + "</span>" +
        '<span class="rev m-only">' + esc(evText) + "</span></span>" +
      '<span class="rtemp"><span><b' + (r.below_frost ? ' class="cold"' : "") + ">" + (cur(r) == null ? "–" : num(cur(r)) + "°") + "</b>" +
        (t != null ? ' <small>→ ' + num(t) + "°</small>" : "") + "</span>" +
        '<span class="bar d-only"><i style="width:' + bar(r) + '%"></i></span></span>' +
      '<span class="rnext d-only"><span>' + esc(evText) + "</span><small>" + esc(preText) + "</small></span>" +
      '<span class="rflags">' + flags + "</span>" + CHEV + "</button></div>";
  }

  // ``force``: id of a room whose row (and panel) must be redrawn even while in use (it was just saved or reset).
  function renderRooms(force) {
    var words = fold($("#q").value).split(/\s+/).filter(Boolean);
    var shown = ROOMS.filter(function (r) { return matches(r, words); });
    // "Evenimente întâi": the rooms with an event on top, soonest first; the rest stay on their floors below
    var withEvent = ORDER === "events" ? shown.filter(function (r) { return r.next_event; })
      .sort(function (a, b) { return eventKey(a) - eventKey(b); }) : [];
    var rest = shown.filter(function (r) { return withEvent.indexOf(r) === -1; });
    var first = withEvent[0] || rest[0];
    if (wide() && (!SEL || !roomById(SEL)) && first) SEL = first.id;
    if (SEL && !roomById(SEL)) SEL = null;
    // rows grouped by floor, in the order the floors first appear
    var groups = [], byFloor = {};
    rest.forEach(function (r) {
      var f = floorOf(r);
      if (!byFloor[f]) { byFloor[f] = { name: f, rooms: [], boilers: [] }; groups.push(byFloor[f]); }
      byFloor[f].rooms.push(r);
      if (r.boiler_name && byFloor[f].boilers.indexOf(r.boiler_name) === -1) byFloor[f].boilers.push(r.boiler_name);
    });
    var markup = (withEvent.length ? '<div class="rgroup" data-key="g:events"><b>Cu eveniment</b><span>' +
        withEvent.length + (withEvent.length === 1 ? " cameră" : " camere") + "</span></div>" +
        withEvent.map(function (r) { return rowHtml(r, true); }).join("") : "") +
      groups.map(function (g) {
        return '<div class="rgroup" data-key="g:' + esc(g.name) + '"><b>' + esc(g.name) + "</b>" +
          (g.boilers.length ? "<span>centrala " + esc(g.boilers.join(", ")) + "</span>" : "") + "</div>" +
          g.rooms.map(function (r) { return rowHtml(r); }).join("");
      }).join("");
    Live.list($("#rooms"), markup ||
      '<div class="nomatch" data-key="none">Nicio cameră nu se potrivește. <button type="button" class="small" id="clear">Șterge filtrele</button></div>', force);
    var ps = $("#print-shown");
    ps.hidden = !shown.length || shown.length === ROOMS.length;
    ps.textContent = "Printează afișate (" + shown.length + ")";
    ps.href = "print?auto=1&rooms=" + encodeURIComponent(shown.map(function (r) { return r.id; }).join(","));
    $("#count").textContent = shown.length === ROOMS.length ? ROOMS.length + " camere" : shown.length + " din " + ROOMS.length + " camere";
    document.querySelectorAll("#tiles button, #chips button").forEach(function (b) {
      var f = b.getAttribute("data-f");
      b.classList.toggle("on", f === FILTER);
      b.setAttribute("aria-pressed", f === FILTER ? "true" : "false");
      var n = ROOMS.filter(TESTS[f]).length;
      if (b.parentNode.id === "tiles") b.querySelector("b").textContent = n;
      else Live.html(b, esc(b.getAttribute("data-label")) + "<b>" + n + "</b>");
    });
    document.querySelectorAll("#order button").forEach(function (b) {
      var on = b.getAttribute("data-order") === ORDER;
      b.classList.toggle("on", on);
      b.setAttribute("aria-pressed", on ? "true" : "false");
    });
    var floors = [];
    ROOMS.forEach(function (r) { if (floors.indexOf(floorOf(r)) === -1) floors.push(floorOf(r)); });
    if (FLOOR && floors.indexOf(FLOOR) === -1) FLOOR = "";
    Live.html($("#floors"), floors.length < 2 ? "" : [""].concat(floors).map(function (f) {
      return '<button type="button" data-floor="' + esc(f) + '" aria-pressed="' + (f === FLOOR) + '"' + (f === FLOOR ? ' class="on"' : "") + ">" + esc(f || "Toate etajele") + "</button>";
    }).join(""));
    renderPanel(force != null && force === SEL);
  }
  document.querySelectorAll("#chips button").forEach(function (b) { b.setAttribute("data-label", b.textContent); });
  $("#q").addEventListener("input", function () { remember("rcp-admin-q", this.value); renderRooms(); });
  $("#q").addEventListener("keydown", function (ev) { if (ev.key === "Escape") { this.value = ""; this.dispatchEvent(new Event("input")); } });
  $("#filters").addEventListener("click", function (ev) {
    var b = ev.target.closest("button[data-f]");
    if (b) {
      var f = b.getAttribute("data-f");
      FILTER = FILTER === f && f !== "all" ? "all" : f;  // a second click on a filter clears it
      remember("rcp-admin-filter", FILTER);
      return renderRooms();
    }
    var o = ev.target.closest("button[data-order]");
    if (o) { ORDER = o.getAttribute("data-order"); remember("rcp-admin-order", ORDER === "events" ? null : ORDER); return renderRooms(); }
    var fl = ev.target.closest("button[data-floor]");
    if (fl) { FLOOR = fl.getAttribute("data-floor"); remember("rcp-admin-floor", FLOOR); renderRooms(); }
  });

  // ------------------------------------------------------------ room panel (desktop: beside the list; phone: full screen)
  var PUSHED = false;
  function openRoom(id) {
    SEL = id;
    remember("rcp-admin-room", id);
    renderRooms();
    loadRoomLog(id);
    var panel = $("#room-panel");
    if (!wide()) {
      document.body.classList.add("room-open");
      if (!PUSHED) { history.pushState({ rcpRoom: id }, ""); PUSHED = true; }
      panel.scrollTop = 0;
      var back = panel.querySelector("[data-close]");
      if (back) back.focus({ preventScroll: true });
    }
  }
  function closeRoom(fromHistory) {
    var id = SEL;
    document.body.classList.remove("room-open");
    if (!wide()) { SEL = null; remember("rcp-admin-room", null); }
    if (PUSHED && !fromHistory) { PUSHED = false; history.back(); }
    PUSHED = false;
    renderRooms();
    var row = id && document.querySelector('#rooms [data-open="' + (window.CSS && CSS.escape ? CSS.escape(id) : id) + '"]');
    if (row) row.focus({ preventScroll: false });
  }
  window.addEventListener("popstate", function () { if (document.body.classList.contains("room-open")) closeRoom(true); });

  // The room page: everything about one room, in five sections that the bar at the top jumps to.
  var SECTIONS = [["now", "Acum"], ["log", "Jurnal"], ["program", "Program"], ["temps", "Temperaturi"], ["plant", "Instalație"], ["access", "Acces oaspeți"]];
  function renderPanel(force) {
    var panel = $("#room-panel"), r = SEL && roomById(SEL);
    if (!r) {
      Live.list(panel, '<div class="p-empty" data-key="empty">Alege o cameră din listă ca să vezi și să schimbi setările ei.</div>');
      return;
    }
    var st = state(r), t = aim(r), ev = r.next_event;
    var head = '<div class="p-head" data-key="head:' + esc(r.id) + '">' +
      '<button type="button" class="p-back" data-close aria-label="Înapoi la camere"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 6-6 6 6 6" fill="none" stroke="currentColor" stroke-width="2"/></svg></button>' +
      '<div class="p-title"><h2>' + esc(r.name) + "</h2><div>" + esc([r.subtitle, r.boiler_name ? "centrala " + r.boiler_name : ""].filter(Boolean).join(" · ")) + "</div></div></div>";
    var sentence = st.text;
    if (st.k === "pre" && ev) sentence = "Preîncălzirea pentru „" + ev.summary + "” (" + time(ev.start) + ") pornește " + when2(ev.precondition_start) + ".";
    else if (st.k === "idle" && ev && !r.pause) sentence = st.text + ". Următorul eveniment: " + ev.summary + ", " + time(ev.start) + ".";
    var issues = roomIssues(r).map(function (i) { return '<span class="issue">' + esc(issueText(i)) + "</span>"; }).join(" ");
    var hero = '<div class="p-hero k-' + st.k + '" data-key="hero:' + esc(r.id) + '">' +
      '<div class="p-temps"><div><span class="plbl">În cameră</span><b class="p-cur' + (r.below_frost ? " cold" : "") + '">' + (cur(r) == null ? "–" : num(cur(r)) + "°") + "</b></div>" +
        (t != null ? '<div class="p-aim"><span class="plbl">Ținta acum</span><b>' + num(t) + "°</b></div>" : "") + "</div>" +
      '<div class="bar"><i style="width:' + bar(r) + '%"></i></div>' +
      '<div class="p-state"><span class="ricon">' + ICON[st.k] + "</span><span>" + esc(sentence) + (st.prog ? ' · <span class="' + (st.late ? "late" : "good") + '">' + esc(st.prog) + "</span>" : "") + "</span></div>" +
      causeLine(r) + thermoLine(r) + (issues ? '<div class="p-issues">' + issues + "</div>" : "") + "</div>";
    var nav = '<nav class="p-nav" aria-label="Secțiunile camerei" data-key="nav">' + SECTIONS.map(function (x) {
      return '<button type="button" data-jump="' + x[0] + '">' + x[1] + "</button>";
    }).join("") + "</nav>";
    var fold = !wide();  // on a phone the sections changed rarely start folded, their summary still shown
    var secs = [
      section(r, "now", "Acum · încălzire manuală", nowSummary(r), manualBlock(r)),
      section(r, "log", "Jurnal · cine a pornit încălzirea", logSummary(r), logBody(r)),
      section(r, "program", "Program", programSummary(r), programBody(r)),
      section(r, "temps", "Temperaturi", tempsSummary(r), tempsBody(r)),
      section(r, "plant", "Instalație", plantSummary(r), plantBody(r), fold),
      section(r, "access", "Acces oaspeți", accessSummary(r), accessBody(r), fold)
    ];
    var keys = ["head:" + r.id, "maint:" + r.id, "pause:" + r.id, "hero:" + r.id].concat(SECTIONS.map(function (x) { return "sec:" + r.id + ":" + x[0]; }));
    Live.list(panel, head + maintCard(r) + pauseCard(r) + hero + nav + secs.join(""), force ? keys : null);
  }
  function section(r, id, title, summary, body, folded) {
    var top = '<h3 class="ptitle">' + esc(title) + '</h3><span class="psum">' + summary + "</span>";
    if (folded) {
      return '<details class="psec" id="sec-' + id + '" data-key="sec:' + esc(r.id) + ":" + id + '"><summary class="phead">' + top +
        "</summary>" + body + "</details>";
    }
    return '<section class="psec" id="sec-' + id + '" data-key="sec:' + esc(r.id) + ":" + id + '"><div class="phead">' + top + "</div>" + body + "</section>";
  }
  function jump(id) {
    var sec = document.getElementById("sec-" + id);
    if (!sec) return;
    if (sec.tagName === "DETAILS") sec.open = true;
    sec.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  var WRENCH = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.4-.6-.6-2.4z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg>';
  // The room's boiler is blocked (Instalație → Blocat): its maintenance message, as the guests see it.
  function maintCard(r) {
    var m = r.maintenance;
    if (!m) return "";
    return '<div class="p-maint" data-key="maint:' + esc(r.id) + '"><span class="ricon">' + WRENCH + "</span><div><b>Centrala " + esc(m.boiler) +
      " e blocată pentru mentenanță</b>" + esc(m.message || "Încălzirea este oprită temporar pentru mentenanță.") +
      "<small>Nu pornește nimic, nici evenimentele. Oaspeții văd acest mesaj și nu pot schimba nimic. Se deblochează din Instalație → Centrale.</small></div></div>";
  }
  // "Warm enough": stop the heating of the event running now. Shown first, and only while the room heats for it.
  function pauseCard(r) {
    var p = r.pause, e = r.event_now, id = esc(r.id), dis = HBUSY[r.id] ? " disabled" : "";
    if (p) {
      return '<div class="p-pause off" data-key="pause:' + id + '"><span class="ricon">' + PAUSED + "</span><div><b>Încălzire oprită până la " + hm(p.until) + "</b>" +
        "<small>" + (p.by === "admin" ? "Oprită din administrare" : "Oprită de oaspeți din pagina camerei") + (p.name ? " (" + esc(p.name) + ")" : "") + " la " + hm(p.at) + " · „" + esc(p.summary) +
        "”. Pornește singură sub " + num(p.resume_below) + " °C.</small></div>" +
        '<div class="hbtns"><button type="button" class="pri" data-pause="resume" data-room="' + id + '"' + dis + ">Pornește din nou</button></div></div>";
    }
    if (!e || r.hold || !(isHeating(r) || r.circuit_on)) return "";
    var long = new Date(e.end) - Date.now() > 65 * 60000;
    return '<div class="p-pause" data-key="pause:' + id + '"><span class="ricon">' + PAUSE + "</span><div><b>E destul de cald? Oprește încălzirea</b>" +
      "<small>Doar pentru „" + esc(e.summary) + "”. Pornește singură dacă temperatura scade sub " + num(e.resume_below) +
      " °C; următorul eveniment se încălzește normal.</small></div>" +
      '<div class="hbtns"><button type="button" class="dark" data-pause="pause" data-room="' + id + '"' + dis + ">Oprește până la " + hm(e.end) + "</button>" +
      (long ? '<button type="button" data-pause="hour" data-room="' + id + '"' + dis + ">Doar 1 h</button>" : "") + "</div></div>";
  }
  var PAUSE = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2c2 4 6 6 6 11a6 6 0 0 1-12 0c0-3 2-5 3-7 1 2 2 3 3 3 0-3-1-5 0-7z" fill="none" stroke="currentColor" stroke-width="2"/><path d="M3 3l18 18" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>';
  var PAUSED = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="7" y="6" width="3.5" height="12" rx="1" fill="currentColor"/><rect x="13.5" y="6" width="3.5" height="12" rx="1" fill="currentColor"/></svg>';

  // Who or what heats the room now (controller), and the room's own log.
  var CAUSE = { event: "evenimentul", preheat: "preîncălzirea pentru", manual: "încălzirea manuală", planned: "perioada programată",
    maintain: "Eco", setback: "temperatura minimă dinaintea evenimentului", frost: "antiîngheț" };
  function causeText(c) {
    var what = CAUSE[c.cause] || c.cause;
    if (c.summary) what += " „" + c.summary + "”";
    if ((c.cause === "maintain" || c.cause === "setback") && c.target != null) what += " " + num(c.target) + " °C";
    if (c.cause === "manual" || c.cause === "planned") what += c.name ? ", pornită de " + c.name + (c.by === "admin" ? " (admin)" : c.by === "guest" ? " (oaspete)" : "")
      : c.by === "admin" ? ", pornită din administrare" : c.by === "guest" ? ", pornită de oaspeți" : "";
    return what;
  }
  function causeLine(r) {
    var c = r.heat_cause;
    if (!c || c.idle_since) return "";
    return '<div class="p-cause">Încălzește pentru <b>' + esc(causeText(c)) + "</b> · din " + esc(when2(c.since)) + (c.shadow ? " · simulare" : "") + "</div>";
  }
  var ROOM_LOG = {}, LOG_MORE = {};
  function loadRoomLog(id) {
    if (!id) return Promise.resolve();
    return fetch("api/audit?limit=100&room=" + encodeURIComponent(id)).then(function (r) { return r.json(); }).then(function (rows) {
      ROOM_LOG[id] = rows;
      if (SEL === id) renderPanel();
    }).catch(function () { /* the next refresh tries again */ });
  }
  // Who made the change: the guest's name, the admin (HA user), or the add-on itself.
  function whoText(a) {
    if (a.action === "heat_start" || a.action === "heat_stop") {
      if (a.cause === "manual" || a.cause === "planned") return a.name ? a.name + (a.by === "admin" ? " · admin" : a.by === "guest" ? " · oaspete" : "") : a.by === "admin" ? "Admin" : "Oaspete";
      return a.cause === "event" || a.cause === "preheat" ? "Eveniment" : "Automat";
    }
    if (a.client === "admin") return "Admin" + (a.name ? " · " + a.name : "");
    if (a.client === "plan") return (a.name || "Program") + " · programat";
    if (a.client === "controller" || a.client === "timer") return "Automat";
    return (a.name || "Oaspete") + " · oaspete";
  }
  function whoKind(a) {
    var w = whoText(a);
    return /oaspete/.test(w) ? "guest" : /admin|Admin/.test(w) ? "admin" : w === "Eveniment" ? "event" : "auto";
  }
  var HEAT_ACTIONS = { heat_start: 1, heat_stop: 1, heating_on: 1, heating_paused: 1, heating_resumed: 1, event_on: 1, guest_preset: 1, set_temperature: 1, hold_end_eco: 1, heating_off: 1, restore_default: 1, setback: 1, heating_until: 1, heating_planned: 1, heating_plan_cancelled: 1, set_hvac_mode: 1, heating_target: 1 };
  function logSummary(r) {
    var rows = ROOM_LOG[r.id];
    if (!rows) return "se încarcă…";
    var last = rows.filter(function (a) { return a.action === "heat_start"; })[0];
    return esc(last ? "ultima pornire " + when2(new Date(last.ts * 1000).toISOString()) + " · " + whoText(last) : rows.length ? rows.length + " înregistrări" : "nicio înregistrare încă");
  }
  function logBody(r) {
    var rows = ROOM_LOG[r.id];
    if (!rows) return '<p class="muted">Se încarcă…</p>';
    var all = !!LOG_MORE[r.id + ":all"];
    var list = all ? rows : rows.filter(function (a) { return HEAT_ACTIONS[a.action]; });
    if (!list.length) return '<p class="muted">Nimic încă. Aici apare cine pornește sau oprește încălzirea: oaspeții (cu numele scris în pagina camerei), evenimentele, Eco sau administrarea.</p>' + logToggle(r, all);
    var n = LOG_MORE[r.id] ? 60 : 12;
    return '<ol class="rlog">' + list.slice(0, n).map(function (a) {
      return '<li class="w-' + whoKind(a) + (a.action === "heat_start" ? " on" : a.action === "heat_stop" ? " off" : "") + '"><time>' + when(a.ts) + '</time><span class="who">' + esc(whoText(a)) +
        "</span><span>" + changeText(a) + "</span></li>";
    }).join("") + "</ol>" +
      '<div class="btns">' + (list.length > n ? '<button type="button" class="small" data-logmore="' + esc(r.id) + '">Mai multe</button>' : "") + logToggle(r, all) + "</div>";
  }
  function logToggle(r, all) {
    return '<button type="button" class="small" data-logall="' + esc(r.id) + '">' + (all ? "Doar încălzirea" : "Toate modificările camerei") + "</button>";
  }

  // One line under each section's title: what is set, without opening it.
  function nowSummary(r) {
    var planned = (r.holds || []).filter(function (x) { return !x.active; }).length;
    return esc((r.hold ? "pornită până la " + hm(r.hold.end) : "oprită") + (planned ? " · " + planned + (planned === 1 ? " perioadă programată" : " perioade programate") : ""));
  }
  function programSummary(r) {
    var n = (r.events || []).length;
    return esc((n ? n + (n === 1 ? " eveniment" : " evenimente") : "niciun eveniment") + " · preîncălzire " + r.lead_minutes + " min");
  }
  function tempsSummary(r) {
    var link = window.Plant && Plant.room(r.id), d = r.default || {}, parts = [];
    if (link && link.category === "event") parts.push("Confort " + num(link.comfort != null ? link.comfort : Plant.defaultTarget()));
    parts.push(r.maintain_temp != null ? "Eco " + num(r.maintain_temp) : "fără Eco");
    if (d.hvac_mode) parts.push("după: " + (MODE_LABEL[d.hvac_mode] || d.hvac_mode) + (d.hvac_mode !== "off" && d.temperature != null ? " " + num(d.temperature) + "°" : ""));
    return esc(parts.join(" · "));
  }
  function plantSummary(r) {
    var link = window.Plant && Plant.room(r.id);
    if (!link) return "";
    return esc([Plant.category(r.id), r.boiler_name, Plant.circuitName(r.id) || "fără circuit",
      link.valve ? "robinet " + (link.valve_open ? "deschis" : "închis") : ""].filter(Boolean).join(" · "));
  }
  function accessSummary(r) {
    return esc([r.pin_enabled ? "PIN activ" : "fără PIN", r.view_only ? "doar vizualizare" : "modificări permise",
      r.open_pages + (r.open_pages === 1 ? " pagină deschisă" : " pagini deschise")].join(" · "));
  }

  // Comfort (from Instalație), Eco and what the room goes back to after events.
  function tempsBody(r) {
    var link = window.Plant && Plant.room(r.id), out = "";
    if (link && link.category === "event") {
      out += '<div class="pline"><div><b>Confort</b><small>Ținta evenimentelor care nu au una proprie</small></div>' +
        '<span class="unit"><input type="number" class="lead-in" step="0.1" min="5" max="30" data-room="' + esc(r.id) + '" data-field="comfort" value="' +
        (link.comfort == null ? "" : link.comfort) + '" placeholder="' + num(Plant.defaultTarget()) + '" aria-label="Confort"> °C</span></div>';
    }
    return out + '<div class="psub">' + maintainBlock(r) + '</div><div class="psub">' + climateBlock(r) + "</div>";
  }
  // Boiler, circuit, valve, sensor and heating category: the same fields as Instalație → Camere și senzori.
  function plantBody(r) {
    var fields = window.Plant && Plant.fields(r.id);
    return (fields ? '<div class="lgrid">' + fields + "</div>" : '<p class="after">Se încarcă…</p>') +
      '<p class="after">Termostat ' + (r.climate ? '<span class="mono">' + esc(r.climate) + "</span> · " + esc(rangeText(r)) : "propriu: niciunul") + "</p>";
  }

  // Live state of the thermostat, read-only.
  var ACTION = { idle: "inactiv", heating: "încălzește", cooling: "răcește", off: "oprit", drying: "dezumidifică", fan: "ventilează", preheating: "preîncălzește" };
  var MODE_LABEL = { off: "Oprit", heat: "Încălzire", cool: "Răcire", auto: "Automat", heat_cool: "Încălzire / răcire", dry: "Uscare", fan_only: "Ventilație" };
  function rangeText(r) {
    var t = "interval " + num(r.set_min) + "–" + num(r.set_max) + " °C";
    var lim = [];
    if (r.entity_min != null && r.entity_min > r.min_temp) lim.push("minimul termostatului " + num(r.entity_min));
    if (r.entity_max != null && r.entity_max < r.max_temp) lim.push("maximul termostatului " + num(r.entity_max));
    return t + (lim.length ? " (limitat de " + lim.join(", ") + ")" : "");
  }
  function thermoLine(r) {
    if (!r.climate) return '<div class="p-thermo">Fără termostat propriu' + (r.circuit ? " · încălzită de circuitul <span class=\"mono\">" + esc(r.circuit) + "</span>" : "") + "</div>";
    if (!r.available) return '<div class="p-thermo"><span class="mono">' + esc(r.climate) + "</span> · indisponibil</div>";
    var parts = [MODE_LABEL[r.hvac_mode] || r.hvac_mode || "–"];
    if (r.preset_mode && r.preset_mode !== "none") parts.push("preset " + presetLabel(r.preset_mode));
    if (r.hvac_mode !== "off" && r.target != null) parts.push("țintă " + num(r.target) + " °C");
    if (r.hvac_action) parts.push(ACTION[r.hvac_action] || r.hvac_action);
    return '<div class="p-thermo">Termostatul: <b>' + esc(parts.join(" · ")) + '</b><br><span class="mono">' + esc(r.climate) + "</span> · " + esc(rangeText(r)) +
      (r.planned ? " · " + r.planned + " perioade planificate" : "") + "</div>";
  }

  // ------------------------------------------------------------ heating
  var PENDING = {}, TIMERS = {};
  // The room's saved settings: what the controls change, applied now and restored after events/timers.
  function climateBlock(r) {
    var head = '<h3 class="plbl">După evenimente și încălzire manuală</h3>';
    if (!r.climate || !r.available) return head + '<p class="after">' + (r.climate ? "Termostat indisponibil." : "Camera nu are termostat propriu; temperatura o ține circuitul centralei.") + "</p>";
    var d = r.default || {};
    var saved = !!d.hvac_mode;
    var temp = PENDING[r.id] != null ? PENDING[r.id] : (d.temperature != null ? d.temperature : r.target);
    var mode = d.hvac_mode || r.hvac_mode;
    var preset = saved ? (d.preset_mode || "none") : (r.preset_mode || "none");
    var stepper = '<div class="stepper' + (PENDING[r.id] != null ? " pending" : "") + '">' +
      '<button type="button" data-temp="' + esc(r.id) + '" data-dir="-1"' + (temp != null && temp <= r.set_min ? " disabled" : "") + ' aria-label="Mai puțin">−</button>' +
      "<b>" + num(temp) + " °C</b>" +
      '<button type="button" data-temp="' + esc(r.id) + '" data-dir="1"' + (temp != null && temp >= r.set_max ? " disabled" : "") + ' aria-label="Mai mult">+</button></div>';
    var modes = (r.hvac_modes || []).map(function (m) {
      return '<option value="' + esc(m) + '"' + (m === mode ? " selected" : "") + ">" + esc(MODE_LABEL[m] || m) + "</option>";
    }).join("");
    var sel = modes ? '<label class="fld">Mod<select class="mode" data-mode="' + esc(r.id) + '">' + modes + "</select></label>" : "";
    var presets = r.preset_modes || [];
    if (presets.length) {
      var opts = presets.slice();
      if (opts.indexOf(preset) === -1) opts.unshift(preset);
      sel += '<label class="fld">Preset<select class="mode preset" data-preset="' + esc(r.id) + '">' + opts.map(function (p) {
        return '<option value="' + esc(p) + '"' + (p === preset ? " selected" : "") + ">" + esc(presetLabel(p)) + "</option>";
      }).join("") + "</select></label>";
    }
    var ecoEnd = r.manual_end === "eco" && presets.indexOf(r.eco_preset) !== -1;
    var note = saved ? "Salvat. Camera revine la aceste setări la finalul evenimentelor din calendar" +
        (ecoEnd ? "; încălzirea manuală se încheie pe presetul Eco al termostatului." : " și al încălzirii manuale.") :
      "Nesalvat încă: arată valorile de acum. După evenimente: " + (r.fallback === "setback" ? "coboară la " + num(r.setback_temp) + " °C" : "oprit") + ".";
    if (saved && r.hold) note += " Încălzirea manuală rulează acum: modificările de aici se aplică la final.";
    var differs = !r.hold && saved && (d.hvac_mode !== r.hvac_mode || (d.preset_mode && d.preset_mode !== (r.preset_mode || "none")) ||
      (d.hvac_mode !== "off" && d.temperature != null && r.target != null && Math.abs(d.temperature - r.target) > 0.01));
    if (differs) note += ' <span class="diff">Termostatul are acum alte valori' + (r.hold ? " (încălzire de la oaspeți)" : "") + ".</span>";
    return head + stepper + (sel ? '<div class="fields">' + sel + "</div>" : "") + '<p class="after">' + note + "</p>";
  }
  // Manual heating, as on the room page: on now for a while (or until an hour), or planned for later.
  var HSTART = {}, HPEND = {}, HTIMERS = {}, PLAN_OPEN = {}, HBUSY = {};
  function dur(m) { return m % 60 ? (m >= 60 ? Math.floor(m / 60) + " h " : "") + (m % 60) + " min" : m / 60 + " h"; }
  function leftText(ms) {
    var m = Math.max(0, Math.round(ms / 60000));
    return "încă " + (m >= 60 ? Math.floor(m / 60) + " h" + (m % 60 ? " " + (m % 60) + " min" : "") : m + " min");
  }
  function hhmmIn(d) { return new Date(d).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: TZ }); }
  function startTemp(r) {
    if (HSTART[r.id] != null) return HSTART[r.id];
    return r.hvac_mode !== "off" && r.target != null ? r.target : (r.default_target_temp || 21);
  }
  // What happens when the manual heating ends.
  function endText(r) {
    var d = r.default || {};
    if (r.manual_end === "eco" && (r.preset_modes || []).indexOf(r.eco_preset) !== -1) return "trece pe presetul Eco al termostatului";
    if (d.hvac_mode) {
      if (d.hvac_mode === "off") return "termostatul se oprește";
      return "revine la " + [MODE_LABEL[d.hvac_mode] || d.hvac_mode, d.preset_mode && d.preset_mode !== "none" ? "preset " + presetLabel(d.preset_mode) : "",
        d.temperature != null ? num(d.temperature) + " °C" : ""].filter(Boolean).join(" · ");
    }
    return r.fallback === "setback" ? "coboară la " + num(r.setback_temp) + " °C" : "termostatul se oprește";
  }
  function hstep(attr, id, v, lo, hi, pending) {
    return '<div class="stepper' + (pending ? " pending" : "") + '">' +
      '<button type="button" ' + attr + '="' + esc(id) + '" data-dir="-1"' + (v <= lo ? " disabled" : "") + ' aria-label="Mai puțin">−</button>' +
      "<b>" + num(v) + " °C</b>" +
      '<button type="button" ' + attr + '="' + esc(id) + '" data-dir="1"' + (v >= hi ? " disabled" : "") + ' aria-label="Mai mult">+</button></div>';
  }
  function manualBlock(r) {
    var head = "";
    if (!r.climate || !r.available) return head + '<p class="after">' + (r.climate ? "Termostat indisponibil." : "Camera nu are termostat propriu.") + "</p>";
    var h = r.hold, id = esc(r.id), dis = HBUSY[r.id] ? " disabled" : "", out;
    if (h) {
      var t = HPEND[r.id] != null ? HPEND[r.id] : (r.target != null ? r.target : h.target);
      out = '<div class="hold on"><span class="ricon">' + FLAME + "</span><div><b>" +
          (h.kind === "planned" ? "Perioadă programată" : "Încălzire pornită") + " · " + num(t) + " °C</b>" +
          "<small>Se încheie la <b>" + hm(h.end) + "</b> · " + leftText(new Date(h.end) - Date.now()) + "</small></div></div>" +
        hstep("data-htemp", r.id, t, r.set_min, r.set_max, HPEND[r.id] != null) +
        '<div class="hbtns"><button type="button" data-hold="extend" data-min="30" data-room="' + id + '"' + dis + ">+30 min</button>" +
          '<button type="button" data-hold="extend" data-min="60" data-room="' + id + '"' + dis + ">+1 h</button>" +
          '<button type="button" class="stop" data-hold="stop" data-room="' + id + '"' + dis + ">Încheie</button></div>" +
        '<div class="huntil"><label>Încheie la <input type="time" data-until="' + id + '" value="' + hhmmIn(h.end) + '"></label>' +
          '<button type="button" class="small" data-hold="until" data-room="' + id + '"' + dis + ">Setează</button></div>";
    } else {
      var d = r.hold_default_minutes || 120, v = startTemp(r);
      var opts = [60, d, d * 2].filter(function (m, i, a) { return a.indexOf(m) === i && m <= (r.hold_max_hours || 12) * 60; }).sort(function (a, b) { return a - b; });
      out = '<p class="after">Pornește încălzirea la temperatura aleasă. Se încheie singură după ' + dur(d) + ", dacă nu alegi altceva.</p>" +
        hstep("data-hstart", r.id, v, r.set_min, r.set_max, false) +
        '<div class="hbtns">' + opts.map(function (m) {
          return '<button type="button" data-hold="start" data-min="' + m + '" data-room="' + id + '"' + (m === d ? ' class="pri"' : "") + dis + ">" + dur(m) + "</button>";
        }).join("") + "</div>" +
        '<div class="huntil"><label>Sau până la <input type="time" data-until="' + id + '" value="' + hhmmIn(Date.now() + d * 60000) + '"></label>' +
          '<button type="button" class="small" data-hold="start-until" data-room="' + id + '"' + dis + ">Pornește</button></div>";
    }
    var planned = (r.holds || []).filter(function (x) { return !x.active; });
    out += planned.map(function (p) {
      return '<div class="plan"><span>' + esc(cap(when2(p.start))) + " – " + hm(p.end) + " · " + num(p.target) + " °C</span>" +
        '<button type="button" class="small" data-hold="cancel" data-id="' + esc(p.id) + '" data-room="' + id + '"' + dis + ">Șterge</button></div>";
    }).join("");
    if (PLAN_OPEN[r.id]) {
      var s0 = new Date(Math.ceil((Date.now() + 3600000) / 1800000) * 1800000);
      out += '<form class="planf" data-plan="' + id + '"><label>De la <input type="time" name="start" required value="' + hhmmIn(s0) + '"></label>' +
        '<label>Până la <input type="time" name="end" required value="' + hhmmIn(s0.getTime() + (r.hold_default_minutes || 120) * 60000) + '"></label>' +
        '<label>Temperatură <input type="number" name="temp" required step="0.1" min="' + r.set_min + '" max="' + r.set_max + '" value="' + startTemp(r) + '"> °C</label>' +
        '<div class="btns"><button type="submit" class="small primary"' + dis + '>Programează</button><button type="button" class="small" data-plan-close="' + id + '">Renunță</button></div></form>';
    } else if (planned.length < 4) {
      out += '<button type="button" class="linkbtn" data-plan-open="' + id + '">+ Programează o perioadă</button>';
    }
    return head + out + '<p class="after">La final, dacă nu urmează un eveniment, ' + esc(endText(r)) + ".</p>";
  }
  function holdSend(id, body, ok) {
    var r = roomById(id);
    HBUSY[id] = true;
    renderRooms(id);
    return sendRoom(id, "hold", body).then(function (row) {
      delete HBUSY[id];
      replaceRoom(row);
      flash(row.name + ": " + ok(row));
      return row;
    }).catch(function (e) {
      delete HBUSY[id];
      renderRooms(id);
      flash((r ? r.name : id) + ": " + e.message);
    });
  }
  function untilValue(id) {
    var el = document.querySelector('#room-panel input[data-until="' + (window.CSS && CSS.escape ? CSS.escape(id) : id) + '"]');
    return el ? el.value : "";
  }
  function holdClick(b) {
    var id = b.getAttribute("data-room"), act = b.getAttribute("data-hold"), r = roomById(id);
    if (!r) return;
    var min = parseInt(b.getAttribute("data-min"), 10);
    if (act === "start") return holdSend(id, { action: "start", minutes: min, temperature: startTemp(r) }, function (row) {
      delete HSTART[id]; return "încălzire pornită până la " + hm(row.hold.end);
    });
    if (act === "start-until") {
      if (!untilValue(id)) return flash("Alege o oră validă.");
      return holdSend(id, { action: "start", until: untilValue(id), temperature: startTemp(r) }, function (row) {
        delete HSTART[id]; return "încălzire pornită până la " + hm(row.hold.end);
      });
    }
    if (act === "extend") return holdSend(id, { action: "extend", minutes: min }, function (row) { return "se încheie la " + hm(row.hold.end); });
    if (act === "until") {
      if (!untilValue(id)) return flash("Alege o oră validă.");
      return holdSend(id, { action: "until", until: untilValue(id) }, function (row) { return "se încheie la " + hm(row.hold.end); });
    }
    if (act === "stop") return holdSend(id, { action: "stop" }, function (row) { return "încălzirea manuală s-a încheiat; " + endText(row); });
    if (act === "cancel") return holdSend(id, { action: "cancel", id: b.getAttribute("data-id") }, function () { return "perioada a fost ștearsă"; });
  }
  function stepHold(id, dir, running) {
    var r = roomById(id);
    if (!r) return;
    if (!running) {
      HSTART[id] = Math.min(r.set_max, Math.max(r.set_min, Math.round((startTemp(r) + dir * 0.1) * 10) / 10));
      return renderRooms(id);
    }
    var base = HPEND[id] != null ? HPEND[id] : (r.target != null ? r.target : r.hold.target);
    HPEND[id] = Math.min(r.set_max, Math.max(r.set_min, Math.round((base + dir * 0.1) * 10) / 10));
    renderRooms(id);
    clearTimeout(HTIMERS[id]);
    HTIMERS[id] = setTimeout(function () {
      var value = HPEND[id];
      sendRoom(id, "hold", { action: "target", temperature: value }).then(function (row) {
        if (HPEND[id] === value) delete HPEND[id];
        replaceRoom(row);
        flash(row.name + ": încălzire manuală la " + num(value) + " °C");
      }).catch(function (e) {
        delete HPEND[id];
        renderRooms(id);
        flash((r ? r.name : id) + ": " + e.message);
      });
    }, 700);
  }
  document.addEventListener("submit", function (ev) {
    var f = ev.target.closest("form[data-plan]");
    if (!f) return;
    ev.preventDefault();
    var id = f.getAttribute("data-plan");
    var body = { action: "plan", start: f.elements.start.value, until: f.elements.end.value, temperature: Number(f.elements.temp.value) };
    if (!body.start || !body.until) return flash("Alege o oră validă.");
    holdSend(id, body, function () { PLAN_OPEN[id] = false; return "perioadă programată " + body.start + "–" + body.until; });
  });

  function stepTemp(id, dir) {
    var r = roomById(id);
    if (!r) return;
    var st = 0.1, base = PENDING[id] != null ? PENDING[id] : (r.target != null ? r.target : 21);
    var v = Math.round((base + dir * st) / st) * st;
    PENDING[id] = Math.min(r.set_max, Math.max(r.set_min, Math.round(v * 100) / 100));
    renderRooms(id);
    clearTimeout(TIMERS[id]);
    TIMERS[id] = setTimeout(function () {
      var value = PENDING[id];
      sendRoom(id, "temperature", { temperature: value }).then(function (row) {
        if (PENDING[id] === value) delete PENDING[id];
        replaceRoom(row);
        flash(row.name + ": ținta e acum " + num(value) + " °C");
      }).catch(function (e) {
        delete PENDING[id];
        renderRooms(id);
        flash(r.name + ": " + e.message);
      });
    }, 700);
  }
  // Temperature the heating controller keeps in the room when it has no event (per room, add-on setting).
  var MPEND = {}, MTIMERS = {};
  function maintainBlock(r) {
    var pending = Object.prototype.hasOwnProperty.call(MPEND, r.id);
    var v = pending ? MPEND[r.id] : r.maintain_temp;
    var note = !r.circuit ? "Camera nu e legată de un circuit (Instalație), deci valoarea nu are efect până o legi."
      : v == null ? "Fără Eco: între evenimente centrala nu pornește pentru această cameră." : "Între evenimente, centrala ține camera la cel puțin " + num(v) + " °C.";
    return '<h3 class="plbl">Eco</h3><div class="stepper' + (pending ? " pending" : "") + '">' +
      '<button type="button" data-maint="' + esc(r.id) + '" data-dir="-1"' + (v == null || v <= 5 ? " disabled" : "") + ' aria-label="Mai puțin">−</button>' +
      "<b>" + (v == null ? "oprit" : num(v) + " °C") + "</b>" +
      '<button type="button" data-maint="' + esc(r.id) + '" data-dir="1"' + (v != null && v >= 25 ? " disabled" : "") + ' aria-label="Mai mult">+</button></div>' +
      (v != null ? '<button type="button" class="wide-btn" data-maint-off="' + esc(r.id) + '">Fără Eco</button>' : "") +
      '<p class="after">' + note + "</p>";
  }
  function saveMaintain(id, value) {
    var r = roomById(id);
    sendRoom(id, "maintain", { temperature: value }).then(function (row) {
      if (MPEND[id] === value) delete MPEND[id];
      replaceRoom(row);
      flash(row.name + (value == null ? ": fără Eco" : ": Eco " + num(value) + " °C"));
    }).catch(function (e) {
      delete MPEND[id];
      renderRooms(id);
      flash((r ? r.name : id) + ": " + e.message);
    });
  }
  function stepMaintain(id, dir) {
    var r = roomById(id);
    if (!r) return;
    var cur = Object.prototype.hasOwnProperty.call(MPEND, id) ? MPEND[id] : r.maintain_temp;
    var v = cur == null ? 16 : Math.min(25, Math.max(5, Math.round((cur + dir * 0.1) * 10) / 10));
    MPEND[id] = v;
    renderRooms(id);
    clearTimeout(MTIMERS[id]);
    MTIMERS[id] = setTimeout(function () { saveMaintain(id, MPEND[id]); }, 700);
  }

  // ------------------------------------------------------------ program
  function programBody(r) {
    var evs = (r.events || []).map(function (e) {
      var d = new Date(e.start);
      return '<li class="ev"><span class="ev-day"><small>' + esc(d.toLocaleDateString("ro-RO", { weekday: "short", day: "numeric", timeZone: TZ })) + "</small><b>" + hm(e.start) + "</b></span>" +
        '<span class="ev-txt"><b>' + esc(e.summary || "(fără titlu)") + "</b>" +
        (e.linked_from ? '<span class="ev-link">pentru evenimentul din ' + esc(e.linked_from_name || e.linked_from) + "</span>" : "") +
        "<small>până la " + hm(e.end) + " · ținta " + num(e.target) + " °C" +
        (e.precondition_start ? " · preîncălzire de la <b>" + when2(e.precondition_start) + "</b>" : "") + "</small></span></li>";
    }).join("");
    return (evs ? '<ul class="evs">' + evs + "</ul>" : '<p class="after">' + (r.calendar ? "Niciun eveniment cu oră în calendar." : "Camera nu are calendar.") + "</p>") +
      '<p class="after">Calendar: <span class="mono">' + esc(r.calendar || "–") + "</span></p>" +
      '<div class="psub"><h3 class="plbl">Preîncălzire</h3>' + leadBlock(r) + "</div>" +
      '<div class="psub"><h3 class="plbl">Încălzește și alte camere</h3>' + linkedBlock(r) + "</div>";
  }
  // Linked heating: events of this room (e.g. 001 Serviciu plen) also heat the rooms ticked here, each with its
  // own preheat so all are warm when the event starts. Every change is saved at once.
  function roomChecks(r, picked, attrs) {
    return '<div class="lk-rooms">' + ROOMS.filter(function (x) { return x.id !== r.id; }).map(function (x) {
      var ok = x.category === "event" && x.circuit, on = picked.indexOf(x.id) !== -1;
      return '<label class="lk-room' + (ok ? "" : " off") + '"' + (ok ? "" : ' title="' + esc(x.circuit ? "Pune camera pe „După evenimentele din calendar” la Instalație" : "Camera nu are circuit") + '"') + ">" +
        '<input type="checkbox" value="' + esc(x.id) + '"' + attrs + (on ? " checked" : "") + (ok || on ? "" : " disabled") + "> " + esc(x.name) + "</label>";
    }).join("") + "</div>";
  }
  function linkedBlock(r) {
    var lk = r.linked || { match: "", rooms: [], events: [] }, id = esc(r.id);
    var names = function (ids) { return ids.map(function (i) { var x = roomById(i); return x ? x.name : i; }); };
    var evs = lk.events.map(function (e) {
      var nm = names(e.rooms);
      return '<details class="lk-ev"><summary><b>' + esc(time(e.start)) + "</b> " + esc(e.summary) +
        '<small>' + (nm.length ? esc(nm.length + (nm.length === 1 ? " cameră: " : " camere: ") + nm.join(", ")) : "nicio cameră") +
        (e.custom ? " · ales doar pentru acest eveniment" : "") + "</small></summary>" +
        roomChecks(r, e.rooms, ' data-lk-ev="' + esc(e.start) + '" data-room="' + id + '"') +
        (e.custom ? '<button type="button" class="small" data-lk-reset="' + esc(e.start) + '" data-room="' + id + '">Ca la regulă</button>' : "") + "</details>";
    }).join("");
    return '<p class="after">Evenimentele acestei camere care se potrivesc încălzesc și camerele bifate. Fiecare cameră pornește la ora ei, ' +
        "după senzorul și circuitul ei, ca toate să fie la țintă la începutul evenimentului. Ținta e Confortul fiecărei camere.</p>" +
      '<label class="lk-match">Evenimente cu organizatorul sau titlul <input type="text" data-lk-match="' + id + '" value="' + esc(lk.match) +
        '" placeholder="001 Serviciu plen"></label>' +
      roomChecks(r, lk.rooms, ' data-lk-rule="' + id + '"') +
      (lk.match ? (evs ? '<h4 class="plbl">Următoarele evenimente care se potrivesc</h4>' + evs :
        '<p class="after">Niciun eveniment din calendar nu se potrivește acum. Organizatorul apare în calendar după actualizarea scriptului de sincronizare (linia „Organizator: …”).</p>') : "");
  }
  // Pre-heat lead before each calendar event, set per room here (events don't carry one).
  function leadBlock(r) {
    var src = r.lead_source === "room" ? "setată doar pentru această cameră" : r.lead_source === "estimated" ? "ora estimată din istoricul centralei (Instalație)"
      : "valoarea comună pentru toate camerele";
    return '<div class="lead"><label>Pornește cu <input type="number" class="lead-in" min="0" max="600" step="5" inputmode="numeric" data-lead="' +
      esc(r.id) + '" value="' + esc(r.lead_minutes) + '" aria-label="Preîncălzire în minute"> min înainte de evenimente</label>' +
      (r.lead_source === "room" ? ' <button type="button" class="small" data-lead-reset="' + esc(r.id) + '">Resetează</button>' : "") +
      '</div><p class="after">Folosește ' + esc(src) + ".</p>";
  }

  // ------------------------------------------------------------ guest access
  var CODE_KIND = { random: "aleator", readable: "ușor de citit", custom: "personalizat" };
  function accessBody(r) {
    var code = r.url.split("/").pop();
    return '<div class="p-qr"><a href="print?auto=1&room=' + encodeURIComponent(r.id) + '" target="_blank" rel="noopener" aria-label="Printează codul QR">' +
        '<img class="qr" alt="Cod QR" src="qr/' + encodeURIComponent(r.id) + ".svg?g=" + r.generation + "&c=" + encodeURIComponent(code) + '"></a>' +
      '<div class="p-qr-txt"><a class="url" href="' + esc(r.url) + '" target="_blank" rel="noopener">' + esc(r.url) + "</a>" +
        '<span class="after">Cod ' + esc(CODE_KIND[r.code_kind] || CODE_KIND.random) + " · " + r.open_pages + (r.open_pages === 1 ? " pagină deschisă" : " pagini deschise") + " acum</span>" +
        (r.code_kind !== "random" && !r.pin_enabled ? '<span class="issue">Link ușor de ghicit: setează un PIN</span>' : "") +
        '<div class="btns"><a class="button small primary" href="' + esc(r.url) + '" target="_blank" rel="noopener">Deschide pagina</a>' +
          '<button type="button" class="small" data-copy="' + esc(r.url) + '">Copiază linkul</button>' +
          '<a class="button small" href="print?auto=1&room=' + encodeURIComponent(r.id) + '" target="_blank" rel="noopener">Printează</a>' +
        '<button type="button" class="small" data-code="' + esc(r.id) + '" data-current="' + esc(r.code_kind !== "random" ? code : "") + '">Cod personalizat</button>' +
        (r.readable_codes && r.code_kind !== "readable" ? '<button type="button" class="small" data-readable="' + esc(r.id) + '">Cod ușor de citit</button>' : "") +
        '<button type="button" class="small" data-rotate="' + esc(r.id) + '">Cod aleator nou</button></div></div></div>' +
      '<div class="plist">' +
        '<div class="pline"><div><b>PIN</b><small>' + (r.pin_enabled ? "Activ: oaspeții îl introduc o dată pe telefon" : "Inactiv: oricine are codul QR poate schimba temperatura") + "</small></div>" +
          '<div class="btns"><button type="button" class="small" data-pin="' + esc(r.id) + '">' + (r.pin_enabled ? "Schimbă" : "Setează PIN") + "</button>" +
          (r.pin_enabled ? '<button type="button" class="small" data-nopin="' + esc(r.id) + '">Șterge</button>' : "") + "</div></div>" +
        '<label class="pline"><div><b>Doar vizualizare</b><small>Oaspeții văd temperatura, dar nu pot modifica nimic.</small></div>' +
          '<span class="switch"><input type="checkbox" data-vo="' + esc(r.id) + '"' + (r.view_only ? " checked" : "") + "><span></span></span></label>" +
        '<div class="pline"><div><b>Text la printare</b><small>' + (esc(r.print_caption) || "(niciunul)") + (r.own_caption ? " · doar această cameră" : "") + "</small></div>" +
          '<button type="button" class="small" data-caption="' + esc(r.id) + '">Modifică</button></div>' +
      '</div><p class="p-foot mono">' + esc(r.id) + "</p>";
  }

  // ------------------------------------------------------------ saving
  var PRESET_LABEL = { none: "Fără preset", away: "Eco", eco: "Eco", comfort: "Confort", home: "Confort", sleep: "Somn",
    boost: "Boost", activity: "Activitate", Winter: "Iarnă", Summer: "Vară", OFF: "Oprit" };
  function presetLabel(p) { return PRESET_LABEL[p] || (p.charAt(0).toUpperCase() + p.slice(1).replace(/_/g, " ")); }
  function roomById(id) { return ROOMS.filter(function (r) { return r.id === id; })[0]; }
  function replaceRoom(updated) {
    ROOMS = ROOMS.map(function (r) { return r.id === updated.id ? updated : r; });
    renderRooms(updated.id);
  }
  function flash(msg) {
    var el = $("#flash");
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(flash.t);
    flash.t = setTimeout(function () { el.hidden = true; }, 5000);
  }
  function sendRoom(id, path, body) {
    return fetch("api/rooms/" + encodeURIComponent(id) + "/" + path, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (b) {
        if (!r.ok) throw new Error(b.error || ("HTTP " + r.status));
        return b;
      });
    });
  }
  document.addEventListener("change", function (ev) {
    // Linked heating: the rule (match text + rooms) and one event's own rooms are saved on every change.
    var lm = ev.target.closest("[data-lk-match], [data-lk-rule]");
    if (lm) {
      var lid = lm.getAttribute("data-lk-match") || lm.getAttribute("data-lk-rule"), box = lm.closest(".psub");
      var picked = [].map.call(box.querySelectorAll("input[data-lk-rule]:checked"), function (i) { return i.value; });
      return sendRoom(lid, "linked", { match: box.querySelector("[data-lk-match]").value, rooms: picked }).then(function (row) {
        replaceRoom(row);
        flash(row.name + ": " + (row.linked.rooms.length ? row.linked.rooms.length + " camere încălzite pentru „" + row.linked.match + "”" : "nicio cameră legată"));
      }).catch(function (e) { flash(e.message); });
    }
    var le = ev.target.closest("[data-lk-ev]");
    if (le) {
      var eid = le.getAttribute("data-room"), start = le.getAttribute("data-lk-ev"), det = le.closest(".lk-ev");
      var eps = [].map.call(det.querySelectorAll("input[data-lk-ev]:checked"), function (i) { return i.value; });
      return sendRoom(eid, "linked/event", { start: start, rooms: eps }).then(function (row) {
        replaceRoom(row);
        flash(row.name + ": camerele pentru acest eveniment au fost salvate");
      }).catch(function (e) { flash(e.message); });
    }
    var pf = ev.target.closest("#room-panel [data-field]");
    if (pf && window.Plant) {
      var fid = pf.getAttribute("data-room"), fr = roomById(fid);
      pf.disabled = true;
      return Plant.save(fid, pf.getAttribute("data-field"), pf.value === "" ? null : pf.value).then(function () {
        flash((fr ? fr.name : fid) + ": salvat");
        return load();
      }).catch(function (e) { flash((fr ? fr.name : fid) + ": " + e.message); renderRooms(fid); });
    }
    var li = ev.target.closest("input[data-lead]");
    if (li) {
      var lid = li.getAttribute("data-lead"), lr = roomById(lid), raw = li.value.trim();
      var mins = Number(raw);
      if (raw === "" || !Number.isInteger(mins) || mins < 0 || mins > 600) {
        renderRooms(lid);
        return flash((lr ? lr.name : lid) + ": preîncălzirea trebuie să fie între 0 și 600 de minute întregi");
      }
      li.disabled = true;
      return sendRoom(lid, "lead_time", { lead_minutes: mins }).then(function (row) {
        replaceRoom(row);
        flash(row.name + ": încălzirea pornește cu " + mins + " min înainte de evenimente");
      }).catch(function (e) { renderRooms(lid); flash((lr ? lr.name : lid) + ": " + e.message); });
    }
    var vo = ev.target.closest("input[data-vo]");
    if (vo) {
      var vid = vo.getAttribute("data-vo"), want = vo.checked;
      vo.disabled = true;
      return sendRoom(vid, "view_only", { view_only: want }).then(function (row) {
        replaceRoom(row);
        flash(row.name + (want ? ": doar vizualizare" : ": oaspeții pot modifica din nou"));
      }).catch(function (e) { renderRooms(vid); flash(e.message); });
    }
    var ps = ev.target.closest("select[data-preset]");
    if (ps) {
      var pid = ps.getAttribute("data-preset"), pr = roomById(pid), preset = ps.value;
      ps.disabled = true;
      return sendRoom(pid, "preset", { preset_mode: preset }).then(function (row) {
        replaceRoom(row);
        flash(row.name + ": preset " + presetLabel(preset));
      }).catch(function (e) {
        renderRooms(pid);
        flash((pr ? pr.name : pid) + ": " + e.message);
      });
    }
    var s = ev.target.closest("select[data-mode]");
    if (!s) return;
    var id = s.getAttribute("data-mode"), r = roomById(id), mode = s.value;
    s.disabled = true;
    sendRoom(id, "mode", { hvac_mode: mode }).then(function (row) {
      replaceRoom(row);
      flash(row.name + ": mod " + (MODE_LABEL[mode] || mode));
    }).catch(function (e) {
      renderRooms(id);
      flash((r ? r.name : id) + ": " + e.message);
    });
  });

  // ------------------------------------------------------------ recent changes
  var ISSUES = { missing_calendar: "fără calendar", missing_climate: "fără termostat", climate_not_found: "termostat inexistent",
    ambiguous_climate: "mai multe termostate", invalid_limits: "limite de temperatură greșite" };
  function issueText(i) {
    var k = String(i).split(":")[0], rest = String(i).slice(k.length);
    return (ISSUES[k] || k.replace(/_/g, " ")) + rest;
  }
  var LOG_Q = "", LOG_ACTION = "all";
  function renderAudit() {
    var words = fold(LOG_Q).split(/\s+/).filter(Boolean);
    var shown = LOGS.filter(function (a) {
      if (LOG_ACTION !== "all" && a.action !== LOG_ACTION) return false;
      var h = fold([a.room, roomById(a.room) ? roomById(a.room).name : "", a.action, a.client, whoText(a), changeText(a)].join(" "));
      return words.every(function (w) { return h.indexOf(w) !== -1; });
    });
    Live.list($("#audit tbody"), shown.map(auditRow).join("") || '<tr data-key="none"><td colspan="4" class="muted">Nicio modificare' + (LOGS.length ? " nu se potrivește." : " încă.") + "</td></tr>");
    $("#log-count").textContent = shown.length === LOGS.length ? LOGS.length + " modificări" : shown.length + " din " + LOGS.length;
  }
  function auditRow(a) {
    return "<tr data-key=\"" + esc(a.ts + "|" + a.room + "|" + a.action) + "\" data-room=\"" + esc(a.room) + "\"><td class=\"a-time\">" + when(a.ts) +
      "</td><td class=\"a-room\">" + esc(roomById(a.room) ? roomById(a.room).name : a.room) + "</td><td class=\"a-change\">" + changeText(a) + "</td><td class=\"a-client\" title=\"" + esc(a.client) + "\">" + esc(whoText(a)) + "</td></tr>";
  }
  $("#logq").addEventListener("input", function () { LOG_Q = this.value; renderAudit(); });
  $("#log-action-filter").addEventListener("change", function () { LOG_ACTION = this.value; renderAudit(); });

  var REASON = {
    event_end: "sfârșit de eveniment", event_removed: "eveniment șters", timer: "timer", stopped: "oprit", preheat: "preîncălzire",
    preheat_warm: "cald înainte de eveniment", event: "eveniment", event_no_sensor: "eveniment fără senzor", frost: "antiîngheț",
    setback: "temperatura minimă de așteptare", coast: "oprire anticipată", test_a: "test A", test_b: "test B", idle: "nimic de încălzit",
    automation_on: "o automatizare preluată a fost repornită", maintain: "Eco", manual: "încălzire manuală",
    paused: "destul de cald", blocked: "centrală blocată pentru mentenanță", eco_set: "Eco setat"
  };
  var FIELD = { boiler: "centrală", circuit: "circuit", valve: "robinet", temperature: "senzor", category: "încălzire", comfort: "confort" };
  function reason(r) { return REASON[r] || String(r || "").replace(/_/g, " "); }
  function when(ts) { return new Date(ts * 1000).toLocaleString("ro-RO", { timeZone: TZ, dateStyle: "short", timeStyle: "short" }); }
  // One line per entry of Recent changes.
  function changeText(a) {
    switch (a.action) {
      case "view_only": return "Pagina camerei: doar vizualizare";
      case "changes_allowed": return "Pagina camerei: modificări permise";
      case "set_preset": return "Preset " + esc(presetLabel(a.old || "none")) + " → " + esc(presetLabel(a.new || "none"));
      case "code_readable": return "Cod QR ușor de citit";
      case "code_custom": return "Cod QR personalizat";
      case "set_hvac_mode": return "Mod " + esc(MODE_LABEL[a.old] || a.old) + " → " + esc(MODE_LABEL[a.new] || a.new);
      case "set_temperature": return num(a.old) + " → " + num(a.new) + " °C";
      case "rotate_token": return "Cod QR înlocuit";
      case "heating_on": return "Încălzire manuală pornită, " + num(a.new) + " °C până la " + hm(a.until);
      case "heating_until": return "Încălzirea manuală se oprește acum la " + hm(a.until);
      case "heating_planned": return "Planificat " + hm(a.start) + "–" + hm(a.until) + ", " + num(a.new) + " °C";
      case "heating_plan_cancelled": return "Perioadă planificată ștearsă";
      case "heating_paused": return "Încălzire oprită pentru „" + esc(a.summary || "eveniment") + "” până la " + hm(a.until) + (a.client === "admin" ? "" : " (oaspeți)");
      case "heating_resumed": return "Încălzirea a pornit din nou (" + (a.reason === "cold" ? "camera s-a răcit" : a.reason === "timer" ? "ora aleasă a trecut"
        : a.client === "admin" ? "din administrare" : "de oaspeți") + ")";
      case "heat_start": return "<b>A pornit încălzirea</b>: " + esc(causeText(a)) + (a.cause === "event" && a.target != null ? ", țintă " + num(a.target) + " °C" : "") + (a.shadow ? " · simulare" : "");
      case "heat_stop": return "<b>S-a oprit încălzirea</b> (" + esc(causeText(a)) + (a.since ? ", a mers " + esc(span(a.since, a.ts)) : "") + ")" +
        (a.reason === "paused" ? " · destul de cald" : "") + (a.shadow ? " · simulare" : "");
      case "guest_preset": return "Pagina camerei: " + (a.new === "eco" || /eco|away/i.test(a.new || "") ? "Eco" : "Încălzire") + " (preset " + esc(presetLabel(a.new || "none")) + ")";
      case "blocked_thermostat_on": return "<b>Termostat pornit din afară cât centrala e blocată</b>: " + esc(a.entity) + " oprit din nou";
      case "blocked_override": return "<b>Pornită din afară cât e blocată</b> (panou sau Home Assistant): " + esc(a.entity) + " oprit din nou";
      case "maintenance_message": return "Mesaj de mentenanță: " + esc(a.new || "textul implicit");
      case "event_on": return "Termostat la " + num(a.new) + " °C pentru " + esc(a.summary || "eveniment");
      case "heating_target": return "Încălzire manuală la " + num(a.new) + " °C, până la " + hm(a.until);
      case "default_temperature": return "Setările camerei: " + num(a.old) + " → " + num(a.new) + " °C (după încălzirea manuală)";
      case "default_preset": return "Setările camerei: preset " + esc(presetLabel(a.old || "none")) + " → " + esc(presetLabel(a.new || "none")) + " (după încălzirea manuală)";
      case "heating_off": return "Încălzire oprită (" + esc(reason(a.reason)) + ")";
      case "setback": return "Coborâtă la " + num(a.new) + " °C (" + esc(reason(a.reason)) + ")";
      case "restore_eco": return "Termostat pe Eco, " + num(a.new) + " °C (" + esc(reason(a.reason)) + ")";
      case "hold_end_eco": return "Încălzire manuală încheiată → Eco (" + esc(a.new) + ")";
      case "restore_default": return "Înapoi la setările camerei: " + esc(MODE_LABEL[a.mode] || a.mode) +
        (a.preset ? " · preset " + esc(presetLabel(a.preset)) : "") + (a.mode !== "off" && a.new != null ? " " + num(a.new) + " °C" : "") + " (" + esc(reason(a.reason)) + ")";
      case "hold_end_kept_for_event": return "Încălzire manuală încheiată, rămâne pornită pentru eveniment";
      case "control": return "Controler: " + esc(a.entity) + " → " + esc(a.new) + " (" + esc(reason(a.reason)) + (a.detail ? ", " + esc(a.detail) : "") + ")";
      case "control_mode": return "Comandă încălzire " + esc(modeName(a.old)) + " → " + esc(modeName(a.new)) +
        ((a.takeover || []).length ? " · preia " + esc(a.takeover.join(", ")) : "") + (a.reason ? " (" + esc(reason(a.reason)) + ")" : "");
      case "control_error": return "Controlerul nu a putut comuta " + esc(a.entity) + ": " + esc(a.error);
      case "notify": return "Notificare: " + esc(a.new) + " · " + esc(a.detail);
      case "test_scheduled": return "Test programat pe " + esc(a.entity) + " pentru " + when(a.new);
      case "test_cancelled": return "Test anulat pe " + esc(a.entity);
      case "lead_mode": return "Preîncălzirea folosește " + (a.new === "estimated" ? "ora estimată" : "timpul fix");
      case "plant_link": return "Instalație: " + Object.keys(FIELD).filter(function (k) { return k in a; })
        .map(function (k) { return FIELD[k] + " " + esc(a[k] == null ? "automat" : a[k]); }).join(", ");
      case "session_note": return "Notă în jurnalul de încălzire: " + esc(a.note || "ștearsă");
      case "print_caption": return "Text la printare: " + esc(a.new);
      case "boiler_floors": return "Etajele centralei: " + esc((a.old || []).join(", ") || "niciunul") + " → " + esc((a.new || []).join(", ") || "niciunul");
      case "maintain_temp": return "Eco: " + (a.old == null ? "oprit" : num(a.old) + " °C") + " → " + (a.new == null ? "oprit" : num(a.new) + " °C");
      case "lead_time": return a.room === "all" ? "Preîncălzire pentru toate camerele: " + esc(a.new) + " min"
        : "Preîncălzire " + esc(a.old) + " → " + esc(a.new) + " min" + (a.source !== "room" ? " (înapoi la valoarea comună)" : "");
      default: return esc(a.action) + " " + esc(a.new || "");
    }
  }
  function span(since, ts) {
    var m = Math.max(0, Math.round((ts * 1000 - new Date(since).getTime()) / 60000));
    return m < 60 ? m + " min" : Math.floor(m / 60) + " h" + (m % 60 ? " " + (m % 60) + " min" : "");
  }
  function modeName(m) { return m === "active" ? "Activ" : m === "shadow" ? "Simulare" : m === "blocked" ? "Blocat" : m === "thermostats" ? "Termostate" : m; }

  // ------------------------------------------------------------ loading
  function load() {
    return fetch("api/status").then(function (r) { return r.json(); }).then(function (s) {
      TZ = s.time_zone || undefined;
      Live.html($("#status"), '<span class="dot ' + (s.ha_connected ? "on" : "") + '"></span>' +
        (s.ha_connected ? "Conectat la Home Assistant" : "Neconectat la Home Assistant") +
        '<span class="d-only"> · URL public <code>' + esc(s.public_url) + "</code> · etichetă <code>" + esc(s.room_label) + "</code> · " + esc(s.time_zone) + "</span>");
      $("#label").textContent = s.room_label;
      return loadRest();
    }).catch(loadRest);
  }
  function loadRest() {
    return Promise.all([
      fetch("api/rooms").then(function (r) { return r.json(); }).then(function (rooms) {
        ROOMS = rooms;
        if (!TESTS[FILTER]) FILTER = "all";
        if (window.Plant && Date.now() - PLANT_AT > 60000) {
          PLANT_AT = Date.now();
          Plant.refresh().then(function () { renderRooms(SEL); }).catch(function () { PLANT_AT = 0; });
        }
        renderRooms();
        loadRoomLog(SEL);  // SEL is known only now on the first load (desktop picks the first room)
        $("#empty").hidden = rooms.length > 0;
        $(".rooms-wrap").hidden = rooms.length === 0;
        $("#filters").hidden = rooms.length === 0;
      }),
      fetch("api/audit?limit=200").then(function (r) { return r.json(); }).then(function (rows) {
        LOGS = rows;
        renderAudit();
      })
    ]);
  }

  // In-page dialog. Browser prompt()/confirm() are blocked inside the HA Ingress
  // panel and the HA mobile app, so nothing here relies on them.
  function dialog(opts) {
    var d = $("#dlg");
    $("#dlg-title").textContent = opts.title;
    $("#dlg-text").textContent = opts.text || "";
    $("#dlg-err").textContent = "";
    var input = $("#dlg-input");
    input.hidden = !opts.input;
    input.value = opts.value || "";
    input.type = opts.text_input ? "text" : "password";
    input.setAttribute("inputmode", opts.text_input ? "text" : "numeric");
    input.maxLength = opts.maxLength || (opts.text_input ? 64 : 8);
    input.placeholder = opts.placeholder || "PIN";
    input.classList.toggle("text", !!opts.text_input);
    var ok = $("#dlg-ok");
    ok.textContent = opts.okLabel || "OK";
    ok.className = opts.danger ? "danger" : "primary";
    ok.disabled = false;
    d.hidden = false;
    if (opts.input) setTimeout(function () { input.focus(); }, 30);
    function close() { d.hidden = true; ok.onclick = null; $("#dlg-cancel").onclick = null; $("#dlg-form").onsubmit = null; }
    $("#dlg-cancel").onclick = close;
    $("#dlg-form").onsubmit = function (ev) {
      ev.preventDefault();
      var value = input.value.trim();
      var err = opts.validate ? opts.validate(value) : null;
      if (err) { $("#dlg-err").textContent = err; return; }
      ok.disabled = true;
      opts.onOk(value).then(function (failure) {
        ok.disabled = false;
        if (failure) { $("#dlg-err").textContent = failure; return; }
        close();
        load();
      });
    };
  }

  function postJson(url, body) {
    return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) {
        if (r.ok) return null;
        return r.text().then(function (t) {
          try { return JSON.parse(t).error || t; } catch (e) { return t || ("Eroare HTTP " + r.status); }
        });
      })
      .catch(function () { return "Add-on-ul nu răspunde."; });
  }

  function validPin(v) { return /^\d{4,8}$/.test(v) ? null : "PIN-ul trebuie să aibă între 4 și 8 cifre."; }

  document.addEventListener("click", function (ev) {
    if (ev.target.closest("#apartments")) return;  // the Apartamente tab has its own buttons (apartments.js)
    var ob = ev.target.closest("button[data-open]");
    if (ob) return openRoom(ob.getAttribute("data-open"));
    if (ev.target.closest("[data-close]")) return closeRoom(false);
    var jb = ev.target.closest("button[data-jump]");
    if (jb) return jump(jb.getAttribute("data-jump"));
    var lm = ev.target.closest("button[data-logmore]");
    if (lm) { LOG_MORE[lm.getAttribute("data-logmore")] = true; return renderPanel(); }
    var la = ev.target.closest("button[data-logall]");
    if (la) { var lk = la.getAttribute("data-logall") + ":all"; LOG_MORE[lk] = !LOG_MORE[lk]; return renderPanel(); }
    var pb = ev.target.closest("button[data-pause]");
    if (pb) {
      var pid = pb.getAttribute("data-room"), pact = pb.getAttribute("data-pause");
      if (pact === "resume") return holdSend(pid, { action: "resume" }, function () { return "încălzirea a pornit din nou"; });
      return holdSend(pid, pact === "hour" ? { action: "pause", minutes: 60 } : { action: "pause" }, function (row) {
        return "încălzire oprită până la " + hm(row.pause.until);
      });
    }
    var cp = ev.target.closest("button[data-copy]");
    if (cp) {
      var url = cp.getAttribute("data-copy");
      return (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject()).then(function () { flash("Link copiat"); },
        function () { flash(url); });
    }
    var menu = $("#all-menu");
    if (menu.open && !menu.contains(ev.target)) menu.open = false;
    if (ev.target.closest(".menu-pop button")) menu.open = false;
    var lkr = ev.target.closest("button[data-lk-reset]");
    if (lkr) {
      return sendRoom(lkr.getAttribute("data-room"), "linked/event", { start: lkr.getAttribute("data-lk-reset"), rooms: null }).then(function (row) {
        replaceRoom(row);
        flash(row.name + ": evenimentul folosește din nou camerele regulii");
      }).catch(function (e) { flash(e.message); });
    }
    var lrb = ev.target.closest("button[data-lead-reset]");
    if (lrb) {
      var lrid = lrb.getAttribute("data-lead-reset");
      lrb.disabled = true;
      return sendRoom(lrid, "lead_time", { lead_minutes: null }).then(function (row) {
        replaceRoom(row);
        flash(row.name + ": preîncălzirea revine la " + row.lead_minutes + " min (valoarea comună)");
      }).catch(function (e) { renderRooms(lrid); flash(e.message); });
    }
    var mb2 = ev.target.closest("button[data-maint]");
    if (mb2) return stepMaintain(mb2.getAttribute("data-maint"), parseInt(mb2.getAttribute("data-dir"), 10));
    var mo = ev.target.closest("button[data-maint-off]");
    if (mo) { var moid = mo.getAttribute("data-maint-off"); clearTimeout(MTIMERS[moid]); MPEND[moid] = null; renderRooms(moid); return saveMaintain(moid, null); }
    var hb = ev.target.closest("button[data-hold]");
    if (hb) return holdClick(hb);
    var hs = ev.target.closest("button[data-hstart]");
    if (hs) return stepHold(hs.getAttribute("data-hstart"), parseInt(hs.getAttribute("data-dir"), 10), false);
    var ht = ev.target.closest("button[data-htemp]");
    if (ht) return stepHold(ht.getAttribute("data-htemp"), parseInt(ht.getAttribute("data-dir"), 10), true);
    var po = ev.target.closest("[data-plan-open]");
    if (po) { PLAN_OPEN[po.getAttribute("data-plan-open")] = true; return renderRooms(po.getAttribute("data-plan-open")); }
    var pc = ev.target.closest("[data-plan-close]");
    if (pc) { PLAN_OPEN[pc.getAttribute("data-plan-close")] = false; return renderRooms(pc.getAttribute("data-plan-close")); }
    var tb = ev.target.closest("button[data-temp]");
    if (tb) return stepTemp(tb.getAttribute("data-temp"), parseInt(tb.getAttribute("data-dir"), 10));
    if (ev.target.id === "clear") {
      $("#q").value = ""; FILTER = "all"; FLOOR = "";
      ["rcp-admin-q", "rcp-admin-filter", "rcp-admin-floor"].forEach(function (k) { remember(k, null); });
      return renderRooms();
    }
    var p = ev.target.closest("[data-pin]");
    if (p) {
      var rid = p.getAttribute("data-pin");
      return dialog({
        title: "PIN pentru " + rid, text: "Între 4 și 8 cifre. Telefoanele care au deblocat deja camera trebuie să introducă noul PIN.",
        input: true, okLabel: "Salvează PIN-ul", validate: validPin,
        onOk: function (v) { return postJson("api/rooms/" + encodeURIComponent(rid) + "/pin", { pin: v }); }
      });
    }
    var n = ev.target.closest("[data-nopin]");
    if (n) {
      var nid = n.getAttribute("data-nopin");
      return dialog({
        title: "Ștergi PIN-ul pentru " + nid + "?", text: "Oricine are codul QR al camerei va putea schimba temperatura.",
        okLabel: "Șterge PIN-ul", danger: true,
        onOk: function () { return postJson("api/rooms/" + encodeURIComponent(nid) + "/pin", { pin: null }); }
      });
    }
    var c = ev.target.closest("[data-code]");
    if (c) {
      var cid = c.getAttribute("data-code");
      return dialog({
        title: "Cod personalizat pentru " + cid,
        text: "Linkul camerei devine …/" + "<cod>. Între 4 și 64 de litere, cifre, - sau _. Codul printat acum nu va mai funcționa. " +
          "Codurile scurte sau ușor de ghicit (de exemplu numărul camerei) pot fi încercate de oricine, așa că setează și un PIN.",
        input: true, text_input: true, placeholder: "ex. camera204-x7k", value: c.getAttribute("data-current"),
        okLabel: "Salvează codul",
        validate: function (v) { return /^[A-Za-z0-9_-]{4,64}$/.test(v) ? null : "Folosește între 4 și 64 de litere, cifre, - sau _."; },
        onOk: function (v) { return postJson("api/rooms/" + encodeURIComponent(cid) + "/code", { code: v }); }
      });
    }
    var cap = ev.target.closest("[data-caption]");
    if (cap) {
      var capId = cap.getAttribute("data-caption"), capRoom = roomById(capId);
      return dialog({
        title: "Text la printare pentru " + (capRoom ? capRoom.name : capId),
        text: "Apare sub codul QR, după codul camerei: „P01 - Termostat” (maxim 80 de caractere; pe autocolant încap ~20). Lasă gol ca să folosești textul comun.",
        input: true, text_input: true, maxLength: 80, placeholder: "ex. Termostat",
        value: capRoom && capRoom.own_caption ? capRoom.print_caption : "",
        okLabel: "Salvează",
        onOk: function (v) { return postJson("api/rooms/" + encodeURIComponent(capId) + "/caption", { caption: v === "" ? null : v }); }
      });
    }
    var rd = ev.target.closest("[data-readable]");
    if (rd) {
      var rid2 = rd.getAttribute("data-readable");
      return dialog({
        title: "Cod ușor de citit pentru " + rid2 + "?",
        text: "Linkul se formează din etajul și numele camerei din Home Assistant, de exemplu …/demisol-d01-sala-sport. Codul printat acum nu va mai funcționa. Oricine știe numele camerei poate ghici linkul, așa că setează și un PIN.",
        okLabel: "Folosește codul ușor de citit",
        onOk: function () { return postJson("api/rooms/" + encodeURIComponent(rid2) + "/readable", {}); }
      });
    }
    var b = ev.target.closest("[data-rotate]");
    if (!b) return;
    var id = b.getAttribute("data-rotate");
    dialog({
      title: "Cod aleator nou pentru " + id + "?", text: "Înlocuiește codul actual (și pe cel personalizat). Codul printat nu mai funcționează imediat. Printează apoi codul nou.",
      okLabel: "Cod aleator nou", danger: true,
      onOk: function () { return postJson("api/rooms/" + encodeURIComponent(id) + "/rotate", {}); }
    });
  });
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && document.body.classList.contains("room-open") && $("#dlg").hidden) closeRoom(false);
  });
  $("#lead-all").addEventListener("click", function () {
    var cur = ROOMS.length ? ROOMS[0].default_lead_minutes : 120;
    dialog({
      title: "Preîncălzire pentru toate camerele",
      text: "Cu câte minute înainte de fiecare eveniment din calendar pornește încălzirea, în toate camerele (0–600). Înlocuiește valorile setate pe camere. Lasă gol ca să revii la 120 min.",
      input: true, text_input: true, maxLength: 3, placeholder: "120", value: String(cur),
      okLabel: "Aplică la toate camerele",
      validate: function (v) { return v === "" || (/^\d{1,3}$/.test(v) && Number(v) <= 600) ? null : "Folosește între 0 și 600 de minute întregi."; },
      onOk: function (v) { return postJson("api/lead_time_all", { lead_minutes: v === "" ? null : Number(v) }); }
    });
  });
  $("#caption-all").addEventListener("click", function () {
    var cur = ROOMS.filter(function (r) { return !r.own_caption; })[0];
    dialog({
      title: "Text la printare pentru toate camerele",
      text: "Apare sub codul QR, după codul camerei: „P01 - Termostat” (maxim 80 de caractere; pe autocolantul de 30 mm încap ~20). Înlocuiește textele setate pe camere. Lasă gol ca să revii la „Termostat”.",
      input: true, text_input: true, maxLength: 80, placeholder: "Termostat",
      value: cur ? cur.print_caption : "",
      okLabel: "Aplică la toate camerele",
      onOk: function (v) { return postJson("api/caption_all", { caption: v === "" ? null : v }); }
    });
  });
  $("#vo-all").addEventListener("click", function () {
    var allLocked = ROOMS.length && ROOMS.every(function (r) { return r.view_only; });
    dialog({
      title: allLocked ? "Permiți modificări în toate camerele?" : "Doar vizualizare în toate camerele?",
      text: allLocked ? "Oaspeții pot schimba din nou temperatura, presetul și încălzirea manuală în toate camerele."
        : "Oaspeții pot deschide în continuare paginile camerelor și văd starea, dar nu pot modifica nimic. Tu poți modifica totul de aici.",
      okLabel: allLocked ? "Permite modificări" : "Doar vizualizare peste tot", danger: !allLocked,
      onOk: function () { return postJson("api/view_only_all", { view_only: !allLocked }); }
    });
  });
  $("#pin-all").addEventListener("click", function () {
    dialog({
      title: "Același PIN pentru toate camerele", text: "Înlocuiește PIN-ul fiecărei camere. Lasă gol ca să ștergi PIN-ul peste tot.",
      input: true, okLabel: "Aplică la toate camerele",
      validate: function (v) { return v === "" ? null : validPin(v); },
      onOk: function (v) { return postJson("api/pin_all", { pin: v || null }); }
    });
  });
  $("#reload").addEventListener("click", function () {
    this.disabled = true;
    var btn = this;
    fetch("api/reload", { method: "POST" }).then(function () { btn.disabled = false; load(); });
  });
  // Height of the sticky header, so the room panel sticks right below it.
  function measureSticky() { document.documentElement.style.setProperty("--top-h", document.querySelector(".top").offsetHeight + "px"); }
  window.addEventListener("resize", measureSticky);
  if (window.ResizeObserver) new ResizeObserver(measureSticky).observe(document.querySelector(".top"));
  measureSticky();
  // The page runs in Home Assistant's frame, which on phones can be taller than what the browser shows:
  // its bottom sits under the browser's address bar. Measure how much is hidden (the frame is same-origin
  // through ingress) so the bottom bar, the dialogs and the full-screen panels stay above it.
  function measureHidden() {
    var h = 0;
    try {
      var fe = window.frameElement, vv = window.parent.visualViewport;
      // The HA companion app and an installed (standalone) HA have no browser bar to hide anything, and their
      // viewport reports the home-indicator area as hidden: the bar then floated above the bottom of the screen.
      var appShell = /Home ?Assistant\//i.test(navigator.userAgent) ||
        (window.parent.matchMedia && window.parent.matchMedia("(display-mode: standalone)").matches);
      if (fe && vv && vv.scale <= 1.01 && !appShell) h = Math.max(0, Math.round(fe.getBoundingClientRect().bottom - (vv.offsetTop + vv.height)));
    } catch (e) { /* not framed by HA: nothing to measure */ }
    // more than an address bar hides (150 px): the keyboard is open, and the bar may stay under it
    document.documentElement.style.setProperty("--hidden-h", (h > 150 ? 0 : h) + "px");
  }
  window.addEventListener("resize", measureHidden);
  try {
    if (window.frameElement && window.parent.visualViewport) {
      window.parent.visualViewport.addEventListener("resize", measureHidden);
      window.parent.visualViewport.addEventListener("scroll", measureHidden);
    }
  } catch (e) { /* ignore */ }
  measureHidden();
  load();
  window.addEventListener("hashchange", function () { if (!$("#view-rooms").hidden || !$("#view-changes").hidden) load(); });
  window.matchMedia("(min-width: 901px)").addEventListener("change", function () { document.body.classList.remove("room-open"); renderRooms(); });
  Live.every(10000, load, function () { return !$("#view-rooms").hidden || !$("#view-changes").hidden; });
})();
