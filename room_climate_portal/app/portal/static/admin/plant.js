(function () {
  "use strict";
  // The Plant and Heating log views of the admin page (#plant, #sessions). Rooms stays in admin.js.
  function $(s) { return document.querySelector(s); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function num(v, d) { return v == null ? "–" : Number(v).toFixed(d == null ? 1 : d).replace(".", ","); }
  function flash(msg) {
    var el = $("#flash");
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(flash.t);
    flash.t = setTimeout(function () { el.hidden = true; }, 5000);
  }
  function post(path, body) {
    return fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (b) {
          if (!r.ok) throw new Error(b.error || "Eroare " + r.status);
          return b;
        });
      });
  }

  // In-page confirmation: confirm() is blocked in the HA Ingress panel and the HA mobile app.
  // ``input``: {value, placeholder} shows a text field; the promise then gives its text (false on cancel).
  function confirmBox(title, text, okLabel, input) {
    return new Promise(function (resolve) {
      var d = $("#dlg"), ok = $("#dlg-ok"), form = $("#dlg-form"), field = $("#dlg-input");
      $("#dlg-title").textContent = title;
      $("#dlg-text").textContent = text;
      $("#dlg-err").textContent = "";
      field.hidden = !input;
      if (input) {
        field.type = "text";
        field.classList.add("text");
        field.maxLength = 300;
        field.value = input.value || "";
        field.placeholder = input.placeholder || "";
        setTimeout(function () { field.focus(); }, 0);
      }
      ok.textContent = okLabel;
      ok.className = "danger";
      ok.disabled = false;
      d.hidden = false;
      function done(v) {
        d.hidden = true; form.onsubmit = null; $("#dlg-cancel").onclick = null;
        field.maxLength = 8; field.placeholder = "PIN"; field.classList.remove("text");
        resolve(v);
      }
      $("#dlg-cancel").onclick = function () { done(false); };
      form.onsubmit = function (ev) { ev.preventDefault(); done(input ? field.value.trim() : true); };
    });
  }
  var ISSUE = { no_circuit: "fără circuit", no_sensor: "fără senzor", sensor_offline: "senzor offline" };
  var PRESET = { Winter: "Iarnă", Summer: "Vară", OFF: "Oprit" };
  var END = { closed: "circuit oprit", opened: "circuit pornit", max_duration: "durată maximă" };
  function onOff(s) { return s === "on" ? "pornită" : s === "off" ? "oprită" : s; }

  // On phones the tables become cards: each cell shows its column name (see admin.css).
  function labelCells(table) {
    var heads = Array.prototype.map.call(table.querySelectorAll("thead th"), function (th) {
      return (th.firstChild && th.firstChild.textContent || th.textContent).trim();
    });
    table.querySelectorAll("tbody tr").forEach(function (tr) {
      Array.prototype.forEach.call(tr.children, function (td, i) {
        if (!td.hasAttribute("colspan") && heads[i]) td.setAttribute("data-label", heads[i]);
      });
    });
  }

  // ------------------------------------------------------------ views
  var VIEWS = ["rooms", "plant", "sessions", "changes", "apartments"];
  function current() {
    var h = location.hash.replace("#", "");
    return VIEWS.indexOf(h) > 0 ? h : "rooms";
  }
  function show() {
    var v = current();
    VIEWS.forEach(function (n) { $("#view-" + n).hidden = n !== v; });
    $(".top .actions").hidden = v !== "rooms";
    document.querySelectorAll(".views a").forEach(function (a) { a.classList.toggle("on", a.getAttribute("data-view") === v); });
    if (v === "plant") loadPlant();
    if (v === "sessions") loadPlant().then(loadSessions).then(loadHistory);
  }
  window.addEventListener("hashchange", show);

  // ------------------------------------------------------------ plant
  // Three sub-tabs: Boilers (a card per boiler, its details below or on a phone screen of their own),
  // Rooms and sensors (the room → boiler/circuit/sensor links) and Shared settings.
  var PLANT = null, CONTROL = null, EST = null, CTL_OPEN = {};
  var CATEGORY = { event: "După evenimentele din calendar", frost: "Doar Eco (fără evenimente)", none: "Nu se încălzește" };
  function roomName(id) {
    var r = PLANT && PLANT.rooms.filter(function (x) { return x.room_id === id; })[0];
    return r ? r.name : id;
  }
  function circuitLabel(c) { return c.name + " · " + c.entity_id; }
  function json(r) { return r.json(); }
  function loadPlant(forceRoom, forceBoiler) {
    return Promise.all([fetch("api/plant").then(json), fetch("api/control").then(json), fetch("api/estimates").then(json)]).then(function (res) {
      PLANT = res[0]; CONTROL = res[1]; EST = res[2];
      fillCircuitFilter();
      if (current() === "plant") renderPlant(forceRoom, forceBoiler);
    });
  }
  function loadControl(force) { return loadPlant(null, force); }
  function wide() { return window.matchMedia("(min-width: 901px)").matches; }

  var PTAB = "boilers", BSEL = null, BTAB = "now", BPUSHED = false;
  try {
    PTAB = sessionStorage.getItem("rcp-plant-tab") || "boilers";
    BSEL = sessionStorage.getItem("rcp-plant-boiler") || null;
    BTAB = sessionStorage.getItem("rcp-plant-btab") || "now";
  } catch (e) { /* ignore */ }
  function remember(k, v) { try { if (v == null) sessionStorage.removeItem(k); else sessionStorage.setItem(k, v); } catch (e) { /* ignore */ } }

  var WHY = {
    blocked: "centrală blocată pentru mentenanță", preheat: "preîncălzire pentru", preheat_warm: "cald înainte de evenimentul din", event: "eveniment în", event_no_sensor: "eveniment (fără senzor) în",
    frost: "antiîngheț în", setback: "păstrează temperatura minimă în", maintain: "Eco în", manual: "încălzire manuală în", coast: "oprire anticipată, evenimentul se termină în",
    test_a: "test A (încălzire) în", test_b: "test B (răcire) în", idle: "nimic de încălzit"
  };
  function decisionText(c, active) {
    var d = c.decision;
    if (!d) return '<span class="muted">se așteaptă prima decizie</span>';
    var isOpen = c.preset_mode === "Winter";
    var verb = d.open ? (isOpen ? "Pornit" : active ? "Pornește" : "Ar porni") : (isOpen ? (active ? "Se oprește" : "Ar opri") : "Oprit");
    var why = WHY[d.reason] || d.reason;
    var who = d.detail ? " " + esc(d.detail.split(", ").map(roomName).join(", ")) : "";
    var p = d.progress;
    var prog = !p ? "" : p.status === "late" ? ' · <span class="late">întârzie: ajunge la țintă pe la ' + hhmm(p.arrival) + "</span>"
      : p.status === "on_track" ? ' · <span class="good">la timp, ajunge la țintă pe la ' + hhmm(p.arrival) + "</span>" : "";
    var extra = d.rooms.filter(function (r) { return r.floor != null || r.coast_min; }).map(function (r) {
      return esc(roomName(r.room)) + (r.floor != null ? " minim " + num(r.floor) + " °C" : "") + (r.coast_min ? " · se oprește cu " + Math.round(r.coast_min) + " min înainte de final" : "");
    }).join("; ");
    return '<b class="' + (d.open ? "kind-heat" : "kind-cool") + '">' + verb + "</b>: " + esc(why) + who + prog +
      (d.held ? ' <span class="late">(așteaptă: o comutare la ' + CONTROL.settings.min_switch_minutes + " min)</span>" : "") +
      (extra ? '<br><span class="muted">' + extra + "</span>" : "");
  }
  function cap(s) { s = String(s || ""); return s.charAt(0).toUpperCase() + s.slice(1); }
  function when2(ts) {
    var d = new Date(ts * 1000), today = new Date(), k = function (x) { return x.toLocaleDateString("ro-RO", { timeZone: TZ }); };
    if (k(d) === k(today)) return "azi " + hhmm(ts);
    if (k(d) === k(new Date(today.getTime() + 86400000))) return "mâine " + hhmm(ts);
    return day(ts);
  }
  // Everything about one boiler, from the three API answers.
  function boilerInfo(b) {
    var pb = PLANT.boilers.filter(function (x) { return x.id === b.id; })[0] || { circuits: [], floors: [], rooms: [] };
    var ests = EST.circuits.filter(function (c) { return b.circuits.some(function (x) { return x.entity_id === c.circuit; }); });
    var per = [];
    ests.forEach(function (c) { (c.rooms || []).forEach(function (e) { per.push({ c: c, e: e }); }); });
    per.sort(function (a, z) { return a.e.start - z.e.start; });
    return { b: b, pb: pb, ests: ests, per: per, open: pb.circuits.some(function (c) { return c.open; }),
      down: pb.circuits.length && pb.circuits.every(function (c) { return !c.available; }) };
  }
  var IC = {
    heat: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2c2 4 6 6 6 11a6 6 0 0 1-12 0c0-3 2-5 3-7 1 2 2 3 3 3 0-3-1-5 0-7z" fill="currentColor"/></svg>',
    pre: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="2"/><path d="M12 7v5l3 2" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
    idle: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 12h12" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"/></svg>',
    issue: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 2 21h20L12 3z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><path d="M12 10v5M12 18h.01" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>'
  };
  IC.off = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="10" width="14" height="10" rx="2" fill="none" stroke="currentColor" stroke-width="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3" fill="none" stroke="currentColor" stroke-width="2"/></svg>';
  // One status per boiler: kind, a title and why.
  function boilerState(info) {
    var b = info.b, active = b.mode === "active", now = Date.now() / 1000;
    if (b.mode === "thermostats") {
      return { k: info.open ? "heat" : "idle", title: info.open ? "Pornită de termostatele camerelor" : "Oprită",
        why: "Termostatul fiecărei camere pornește centrala. Add-on-ul setează doar ținta termostatelor pentru evenimente, Eco și încălzirea manuală." };
    }
    if (b.mode === "blocked") {
      return { k: info.open ? "issue" : "off", title: info.open ? "Blocată · pornită din afară, se oprește" : "Blocată · mentenanță",
        why: b.message || "Toate circuitele rămân oprite, orice ar cere camerele." };
    }
    var d = (b.circuits.filter(function (c) { return c.decision; })[0] || {}).decision;
    var who = d && d.detail ? " " + d.detail.split(", ").map(roomName).join(", ") : "";
    var why = d ? cap((WHY[d.reason] || d.reason) + who) : "";
    var next = info.per.filter(function (x) { return x.e.start > now; })[0];
    var nextText = next ? "pornește " + when2(next.e.start) + " pentru " + roomName(next.e.room) + " (" + next.e.event_summary + ", " + hhmm(next.e.event_start) + ")" : "";
    if (info.down) return { k: "issue", title: "Indisponibil", why: "Circuitul nu răspunde în Home Assistant." };
    if (info.open) return { k: "heat", title: d && !d.open ? (active ? "Pornit · se oprește" : "Pornit · simularea l-ar opri") : "Pornit", why: why || "Pornit din altă parte (automatizare sau manual)." };
    if (d && d.open) return { k: "heat", title: active ? "Pornește acum" : "Ar porni (simulare)", why: why };
    if (next && next.e.start - now < 86400) return { k: "pre", title: "Oprit · " + nextText.split(" pentru ")[0], why: "Pentru " + nextText.split(" pentru ").slice(1).join(" pentru ") };
    return { k: "idle", title: "Oprit", why: next ? cap(nextText) : "Niciun eveniment cu oră în calendarele camerelor lui." };
  }
  // The next 24 h: preheating (hatched) and the events themselves (solid).
  function timeline(info) {
    var now = Date.now() / 1000, span = 86400, segs = "";
    function pct(t) { return Math.max(0, Math.min(100, (t - now) / span * 100)); }
    info.per.forEach(function (x) {
      var e = x.e;
      if (e.start > now + span || e.event_end < now) return;
      if (e.event_start > now) segs += '<i class="tl-pre" style="left:' + pct(e.start).toFixed(1) + "%;width:" + Math.max(0.8, pct(e.event_start) - pct(e.start)).toFixed(1) + '%"></i>';
      segs += '<i class="tl-ev" style="left:' + pct(e.event_start).toFixed(1) + "%;width:" + Math.max(0.8, pct(e.event_end) - pct(e.event_start)).toFixed(1) + '%"></i>';
    });
    if (info.open) segs += '<i class="tl-now"></i>';
    return '<div class="tl" role="img" aria-label="Următoarele 24 de ore: preîncălzirea hașurat, evenimentele plin">' + segs + "</div>" +
      '<div class="tl-axis"><span>acum</span><span>+12 h</span><span>+24 h</span></div>';
  }
  function modeButtons(b) {
    return '<span class="seg mode-seg" role="group" aria-label="Mod de comandă">' + [["shadow", "Simulare", ""], ["active", "Activ", " act"], ["thermostats", "Termostate", " act"], ["blocked", "Blocat", " blk"]].map(function (m) {
      var on = b.mode === m[0];
      return '<button type="button" data-mode="' + m[0] + '"' + (on ? ' class="on' + m[2] + '"' : "") + ' aria-pressed="' + on + '">' + m[1] + "</button>";
    }).join("") + "</span>";
  }
  function roomTemp(id) { var r = PLANT.rooms.filter(function (x) { return x.room_id === id; })[0]; return r ? r.temp_now : null; }
  function isCold(id) { return PLANT.rooms.some(function (x) { return x.room_id === id && x.below_frost; }); }
  function boilerRooms(b) {
    var out = [];
    b.circuits.forEach(function (c) { c.rooms.forEach(function (r) { if (!out.some(function (o) { return o.room === r.room; })) out.push(r); }); });
    return out;
  }
  function floorNames(info) {
    var floors = PLANT.floors || [];
    var name = function (id) { var f = floors.filter(function (x) { return x.id === id; })[0]; return f ? f.name : id; };
    return (info.pb.floors || []).map(name).concat((info.pb.rooms || []).map(roomName));
  }
  function boilerCard(b) {
    var info = boilerInfo(b), st = boilerState(info);
    var d = (b.circuits.filter(function (c) { return c.decision; })[0] || {}).decision;
    var heated = d && d.open && d.detail ? d.detail.split(", ") : [];
    var rooms = boilerRooms(b).map(function (r) {
      var t = roomTemp(r.room);
      return '<span class="rchip' + (heated.indexOf(r.room) !== -1 ? " on" : "") + (isCold(r.room) ? " cold" : "") + '"' + (isCold(r.room) ? ' title="Sub antiîngheț"' : "") + "><i></i>" + esc(r.name) + (t != null ? " <b>" + num(t) + "°</b>" : "") + "</span>";
    }).join("") || '<span class="muted">Nicio cameră legată</span>';
    var fl = floorNames(info);
    var meta = [fl.length ? "Încălzește: " + fl.join(", ") : "Niciun etaj ales",
      b.takeover.length ? "preia " + b.takeover.length + (b.takeover.length === 1 ? " automatizare" : " automatizări") : "nu preia automatizări"].join(" · ");
    var sel = b.id === BSEL;
    return '<article class="bcard k-' + st.k + (sel ? " sel" : "") + '" data-boiler="' + esc(b.id) + '" data-key="' + esc(b.id) + '">' +
      '<div class="bc-head"><div><h3>' + esc(b.name) + '</h3><div class="mono muted">' + esc(b.circuits.map(function (c) { return c.entity_id; }).join(", ")) + "</div></div>" + modeButtons(b) + "</div>" +
      '<div class="bstate"><span class="ricon">' + IC[st.k] + "</span><div><b>" + esc(st.title) + "</b><span>" + esc(st.why) + "</span></div></div>" +
      timeline(info) +
      '<div class="rchips">' + rooms + "</div>" +
      '<div class="bc-foot"><span class="muted">' + esc(meta) + '</span><button type="button" class="small" data-bopen="' + esc(b.id) + '"' + (sel ? ' aria-current="true"' : "") + ">" +
        (sel && wide() ? "Detalii afișate ↓" : "Detalii") + "</button></div></article>";
  }

  // ------------------------------------------------------------ one boiler: details
  var BTABS = [["now", "Acum"], ["rooms", "Camere"], ["control", "Comandă"]];
  function renderDetail(force) {
    var box = $("#boiler-detail");
    var b = BSEL && CONTROL.boilers.filter(function (x) { return x.id === BSEL; })[0];
    if (!b) { Live.list(box, ""); return; }
    var info = boilerInfo(b), st = boilerState(info), id = esc(b.id);
    var fl = floorNames(info);
    var head = '<div class="bd-head" data-key="h:' + id + '" data-boiler="' + id + '">' +
      '<button type="button" class="p-back" data-bclose aria-label="Înapoi la centrale"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 6-6 6 6 6" fill="none" stroke="currentColor" stroke-width="2"/></svg></button>' +
      '<div class="p-title"><h2>' + esc(b.name) + " · detalii</h2><div>" + esc(fl.length ? "Încălzește: " + fl.join(", ") : "Niciun etaj ales") + "</div></div></div>";
    var top = '<div class="bd-top k-' + st.k + '" data-key="top:' + id + '" data-boiler="' + id + '">' + modeButtons(b) +
      '<div class="bstate"><span class="ricon">' + IC[st.k] + "</span><div><b>" + esc(st.title) + "</b><span>" + esc(st.why) + "</span></div></div></div>";
    var tabs = '<div class="p-tabs bd-tabs" role="tablist" data-key="tabs:' + BTAB + '">' + BTABS.map(function (x) {
      return '<button type="button" role="tab" data-btab="' + x[0] + '" aria-selected="' + (x[0] === BTAB) + '"' + (x[0] === BTAB ? ' class="on"' : "") + ">" + x[1] + "</button>";
    }).join("") + "</div>";
    var sec = function (k, html) { return '<section class="bsec' + (k === BTAB ? " on" : "") + '" data-key="' + k + ":" + id + '" data-boiler="' + id + '">' + html + "</section>"; };
    var body = '<div class="bd-cols" data-key="cols:' + id + '">' + sec("now", nowSection(b, info)) + sec("rooms", roomsSection(b, info)) + sec("control", controlSection(b)) + "</div>";
    Live.list(box, head + top + tabs + body, force ? ["h:" + b.id, "top:" + b.id, "now:" + b.id, "rooms:" + b.id, "control:" + b.id] : null);
    box.querySelectorAll("[data-chart-box]").forEach(function (cb) {
      if (cb.childNodes.length) return;
      var cid = cb.getAttribute("data-chart-box"), circ = b.circuits.filter(function (x) { return x.entity_id === cid; })[0];
      var room = cb.getAttribute("data-room") || ((circ.rooms.filter(function (r) { return r.sensor; })[0] || {}).room);
      var now = Date.now() / 1000;
      chart(cb, cid, room, now - 86400, now);
    });
  }
  function nowSection(b, info) {
    var cards = info.per.map(function (x) { return estimateCard(x.c, x.e); }).join("") ||
      '<p class="muted">Nicio estimare: niciuna dintre camerele ei nu are un eveniment cu oră în calendar.</p>';
    var charts = b.circuits.map(function (c) {
      var first = info.per.filter(function (x) { return x.c.circuit === c.entity_id; })[0];
      var room = first ? first.e.room : "";
      return (b.circuits.length > 1 ? '<div class="muted">' + esc(c.name) + "</div>" : "") +
        '<div class="chart-box" data-chart-box="' + esc(c.entity_id) + '" data-room="' + esc(room) + '" data-keep="chart:' + esc(c.entity_id) + ":" + esc(room) + '"></div>';
    }).join("");
    return '<div class="bcol"><h3 class="plbl">Ultimele 24 h</h3>' + charts + "</div>" +
      '<div class="bcol"><h3 class="plbl">Ora estimată de pornire</h3>' + cards + "</div>";
  }
  function estimateCard(c, e) {
    var status = e.status === "heat_now" ? '<span class="late">ar trebui să încălzească acum' + (c.open_now ? "" : ", circuitul e oprit") + "</span>"
      : e.status === "warm" ? '<span class="good">e deja destul de cald</span>' : "";
    var calc = e.lead_min === 0 ? "Camera are deja " + num(e.target) + " °C sau mai mult."
      : e.dead_min == null ? "" : minutes(e.dead_min) + " până ajunge căldura + " + minutes(e.heat_min) + " ca să urce " + num(e.delta) + " °C cu " + num(e.rate, 2) + " °C/h" +
        (e.n_open > 1 ? " (" + e.n_open + " circuite pornite deodată: " + Math.round(e.share * 100) + "% din " + num(e.rate_alone, 2) + " °C/h)" : "") +
        " + " + minutes(e.margin_min) + " rezervă";
    var diff = e.fixed_start - e.start;
    return '<div class="est">' +
      '<div class="est-h"><b>' + esc(roomName(e.room)) + '</b><span class="conf conf-' + esc(e.confidence) + '">' + esc(CONF[e.confidence] || "") + "</span></div>" +
      '<span class="muted">' + esc(e.event_summary) + " · " + esc(day(e.event_start)) + " · " + num(e.target) + " °C</span>" +
      '<span>pornește <b class="est-start">' + esc(when2(e.start)) + '</b> <span class="muted">(' + minutes(e.lead_min) + " înainte)</span></span>" + status +
      (calc ? '<small class="muted">' + calc + "</small>" : "") +
      '<small class="muted">' + num(e.t_now) + " → " + num(e.t_at_start) + " °C la pornire" + (e.assumed_temp ? " (fără senzor, valoare presupusă)" : "") +
        " · " + e.runs + (e.runs === 1 ? " rulare" : " rulări") + " · fix: " + hhmm(e.fixed_start) +
        (diff ? ", estimarea e cu " + minutes(Math.abs(diff) / 60) + (diff > 0 ? " mai devreme" : " mai târziu") : "") + "</small></div>";
  }
  function roomsSection(b, info) {
    var list = boilerRooms(b).map(function (r) {
      var link = PLANT.rooms.filter(function (x) { return x.room_id === r.room; })[0] || {};
      var t = roomTemp(r.room);
      return '<li class="bline"><div><b>' + esc(r.name) + '</b><small class="mono muted">' + esc(r.sensor || "fără senzor") + "</small>" +
        "<small>" + esc(CATEGORY[link.category] || "") + "</small></div><b class=\"bt" + (isCold(r.room) ? " cold" : "") + "\">" + (t == null ? "–" : num(t) + "°") + "</b></li>";
    }).join("");
    return '<div class="bcol"><h3 class="plbl">Camerele ei</h3>' + (list ? '<ul class="blist">' + list + "</ul>" : '<p class="muted">Nicio cameră legată.</p>') +
      '<p class="muted small">Centrala, circuitul și senzorul fiecărei camere se schimbă la <a href="#plant" data-ptab="rooms">Camere și senzori</a>.</p></div>' +
      '<div class="bcol">' + floorsBlock(info) + "</div>";
  }
  // Which HA floors a boiler heats by default: every room on them is linked to its circuit unless the room's
  // own setting says otherwise.
  function floorsBlock(info) {
    var b = info.pb, floors = PLANT.floors || [];
    var boxes = floors.map(function (f) {
      var other = PLANT.boilers.filter(function (o) { return o.id !== b.id && (o.floors || []).indexOf(f.id) !== -1; })[0];
      return '<label class="auto"><input type="checkbox" data-floor="' + esc(f.id) + '"' + ((b.floors || []).indexOf(f.id) !== -1 ? " checked" : "") + "> " +
        esc(f.name) + (other ? ' <span class="muted">(acum la ' + esc(other.name) + ")</span>" : "") + "</label>";
    }).join("");
    var now = floorNames(info);
    return '<h3 class="plbl">Etajele ei</h3><p class="muted small">Încălzește implicit camerele de pe: <b>' + (now.length ? esc(now.join(", ")) : "niciun etaj") + "</b></p>" +
      '<div class="autos">' + (boxes || '<span class="muted">Nu există etaje în Home Assistant.</span>') + "</div>" +
      '<button type="button" class="small primary" data-save-floors="' + esc(b.id) + '">Salvează etajele</button>';
  }
  function controlSection(b) {
    var active = b.mode === "active";
    var circ = b.circuits.map(function (c) {
      return '<div class="bctl"><b>' + esc(c.name) + '</b> <span class="mono muted">' + esc(c.entity_id) + "</span>" +
        "<div>" + decisionText(c, active) + "</div>" +
        (c.last_switch ? '<small class="muted">Ultima comutare făcută de add-on: ' + esc(day(c.last_switch)) + "</small>" : "") +
        '<div class="btest">' + testText(c) + "</div></div>";
    }).join("");
    var boxes = CONTROL.automations.map(function (a) {
      return '<label class="auto"><input type="checkbox" data-auto="' + esc(a.entity_id) + '"' + (b.takeover.indexOf(a.entity_id) !== -1 ? " checked" : "") +
        "> " + esc(a.name) + ' <span class="muted">' + esc(onOff(a.state)) + "</span></label>";
    }).join("");
    var take = b.takeover.map(function (a) {
      var auto = CONTROL.automations.filter(function (x) { return x.entity_id === a; })[0];
      return esc(auto ? auto.name : a) + (auto ? ' <span class="muted">(' + esc(onOff(auto.state)) + ")</span>" : "");
    }).join(", ") || '<span class="muted">niciuna</span>';
    var maint = '<div class="bmaint' + (b.mode === "blocked" ? " on" : "") + '"><h3 class="plbl">Mesaj de mentenanță</h3>' +
      '<p class="muted small">Apare pe paginile camerelor acestei centrale (administrare și codul QR) cât timp e pe <b>Blocat</b>.</p>' +
      '<div class="hrow"><input type="text" maxlength="300" data-maint-msg value="' + esc(b.message || "") + '" placeholder="' + esc(MAINT_DEFAULT) + '" aria-label="Mesaj de mentenanță">' +
      '<button type="button" class="small primary" data-save-message>Salvează</button></div></div>';
    return maint + '<div class="bcol"><h3 class="plbl">Ce face acum</h3>' + circ + "</div>" +
      '<div class="bcol"><h3 class="plbl">Automatizări preluate</h3><p class="small">' + take + "</p>" +
      '<p class="muted small">Pe Activ, Termostate sau Blocat, add-on-ul le oprește pe acestea; blueprint-ul watchdog le repornește dacă add-on-ul se oprește.</p>' +
      "<details" + (CTL_OPEN[b.id] ? " open" : "") + '><summary>Alege automatizările</summary><input type="search" class="auto-q" placeholder="Filtrează automatizările" aria-label="Filtrează automatizările">' +
      '<div class="autos">' + boxes + '</div><button type="button" class="small primary" data-save-takeover>Salvează</button></details></div>';
  }
  var MAINT_DEFAULT = "Încălzirea este oprită temporar pentru mentenanță.";
  function testText(c) {
    var e = c.experiment;
    if (e) {
      var phase = e.phase === "A" ? "încălzește de la " + hhmm(e.a_start) : e.phase === "B" ? "se răcește de la " + hhmm(e.b_start) : "începe " + day(e.start);
      return "Test (" + esc(roomName(e.room)) + "): " + esc(phase) + ' <button type="button" class="small" data-test-cancel="' + esc(c.entity_id) + '">Anulează testul</button>';
    }
    var t = new Date(); t.setHours(22, 0, 0, 0);
    if (t < new Date()) t.setDate(t.getDate() + 1);
    var local = new Date(t.getTime() - t.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    return '<details class="test"><summary>Pornește un test (A, apoi B)</summary>' +
      '<label>Început <input type="datetime-local" data-test-start value="' + local + '"></label>' +
      '<label>Încălzește până la +<input type="number" step="0.1" min="0.5" max="10" value="3" data-test-rise> °C</label>' +
      '<label>sau cel mult <input type="number" step="0.5" min="0.5" max="12" value="4" data-test-max> h</label>' +
      '<label>apoi oprit <input type="number" step="1" min="0" max="24" value="8" data-test-cool> h</label>' +
      '<button type="button" class="small primary" data-test-run="' + esc(c.entity_id) + '">Programează</button></details>';
  }

  // ------------------------------------------------------------ plant: render
  function renderPlant(forceRoom, forceBoiler) {
    if (["boilers", "rooms", "settings"].indexOf(PTAB) === -1) PTAB = "boilers";
    document.querySelectorAll("#plant-tabs [data-ptab]").forEach(function (b) {
      var on = b.getAttribute("data-ptab") === PTAB;
      b.classList.toggle("on", on);
      b.setAttribute("aria-selected", on);
    });
    ["boilers", "rooms", "settings"].forEach(function (t) { $("#ptab-" + t).hidden = t !== PTAB; });
    var act = CONTROL.boilers.filter(function (b) { return b.mode === "active"; }).length;
    var blk = CONTROL.boilers.filter(function (b) { return b.mode === "blocked"; }).length;
    var thr = CONTROL.boilers.filter(function (b) { return b.mode === "thermostats"; }).length;
    var open = PLANT.boilers.reduce(function (n, b) { return n + b.circuits.filter(function (c) { return c.open; }).length; }, 0);
    Live.html($("#plant-sum"), "<b>" + act + "</b> pe Activ · " + (thr ? "<b>" + thr + "</b> pe termostate · " : "") + "<b>" + (CONTROL.boilers.length - act - blk - thr) + "</b> pe Simulare" + (blk ? " · <b>" + blk + "</b> blocate" : "") + " · <b>" + open + "</b> " +
      (open === 1 ? "circuit pornit" : "circuite pornite") + " · afară " + (EST.outdoor == null ? "necunoscut" : num(EST.outdoor) + " °C") +
      (EST.forecast ? " · cu prognoză" : ""));
    var s = CONTROL.settings;
    var cold = PLANT.rooms.filter(function (r) { return r.below_frost; });
    Live.html($("#plant-alerts"), cold.length ? '<div class="alert red"><span class="ricon">' + IC.issue + "</span><span><b>Sub antiîngheț (" + num(s.frost_temp) + " °C):</b> " +
      cold.map(function (r) { return esc(r.name) + " " + num(r.temp_now) + " °C"; }).join(" · ") +
      ". Centrala nu pornește pentru asta; setează Eco pe cameră dacă trebuie ținută caldă.</span></div>" : "");
    if (wide() && (!BSEL || !CONTROL.boilers.some(function (b) { return b.id === BSEL; })) && CONTROL.boilers.length) BSEL = CONTROL.boilers[0].id;
    Live.list($("#control"), CONTROL.boilers.map(boilerCard).join("") || '<p class="empty" data-key="none">Nicio centrală. Adaugă-le în <code>/data/topology.json</code>.</p>', forceBoiler);
    var un = $("#est-unlinked");
    un.hidden = !EST.unlinked.length;
    Live.html(un, EST.unlinked.length ? "Camere cu evenimente, dar fără circuit (fără estimare): " + EST.unlinked.map(function (u) {
      return "<b>" + esc(u.name) + "</b> " + esc(day(u.event_start));
    }).join(" · ") : "");
    renderDetail(forceBoiler != null && forceBoiler === BSEL);
    renderLinks(forceRoom);
    renderSettings();
  }
  function renderSettings() {
    var s = CONTROL.settings;
    function card(name, value, help, warn) {
      return '<div class="scard' + (warn ? " warn" : "") + '" data-key="' + esc(name) + '"><div class="s-h"><b>' + esc(name) + '</b><b class="s-v">' + value + "</b></div><span>" + help + "</span></div>";
    }
    Live.list($("#settings-grid"), [
      card("Antiîngheț (doar alertă)", num(s.frost_temp) + " °C", "O cameră sub această temperatură apare cu roșu și primești o notificare. Nu pornește centrala: temperatura ținută între evenimente se setează pe fiecare cameră, la Eco."),
      card("Histerezis", "−" + num(s.hysteresis_minus) + " / " + (s.hysteresis_plus < 0 ? "−" : "+") + num(Math.abs(s.hysteresis_plus)) + " °C",
        "Pentru o țintă de 22 °C, circuitul pornește la " + num(22 - s.hysteresis_minus) + " °C și se oprește la " + num(22 + s.hysteresis_plus) + " °C" +
        (s.hysteresis_plus < 0 ? ", înainte de țintă, ca inerția camerei să o ducă până la țintă." : ".") + " Se aplică evenimentelor, preîncălzirii, încălzirii manuale și Eco."),
      card("Minute între comutări", s.min_switch_minutes + " min", "Cel mai scurt timp între două comutări ale aceluiași circuit."),
      card("Oprire anticipată", num(s.coast_drop) + " °C · " + s.max_coast_minutes + " min", "Încălzirea se oprește înainte de finalul evenimentului cât timp camera pierde cel mult atât până la final."),
      card("Cea mai lungă preîncălzire", num(s.max_preheat_hours) + " h", "Înaintea unui eveniment, camera nu coboară sub temperatura din care preîncălzirea ar dura mai mult de atât."),
      card("Minimul înainte de evenimente", num(s.setback_horizon_hours, 0) + " h", "Temperatura minimă de așteptare se aplică doar dacă următorul eveniment e în acest interval."),
      card("Temperatura de afară", EST.outdoor == null ? "–" : num(EST.outdoor) + " °C", EST.forecast ? "Estimările folosesc prognoza pentru fiecare interval de preîncălzire." : "Fără prognoză: setează weather_entity."),
      card("Semnal de funcționare", "", "<code>" + esc(CONTROL.heartbeat) + "</code>: blueprint-ul watchdog repornește automatizările preluate dacă add-on-ul nu mai răspunde.")
    ].join(""));
    var est = EST.lead_mode === "estimated";
    Live.html($("#lead-mode-card"), '<div class="s-h"><b>Ora de pornire afișată pe paginile camerelor</b><span class="seg" id="lead-mode">' +
      '<button type="button"' + (est ? "" : ' class="on"') + ' data-lead="fixed">Timpul fix</button><button type="button"' + (est ? ' class="on"' : "") + ' data-lead="estimated">Ora estimată</button></span></div>' +
      "<span>Paginile camerelor și senzorii <code>sensor.*_next_precondition</code> folosesc " + (est ? "ora estimată din istoricul centralei" : "minutele fixe de preîncălzire setate pe cameră") + ".</span>");
  }

  // ------------------------------------------------------------ plant: actions
  function openBoiler(id) {
    BSEL = id; remember("rcp-plant-boiler", id);
    renderPlant();
    if (!wide()) {
      document.body.classList.add("boiler-open");
      if (!BPUSHED) { history.pushState({ rcpBoiler: id }, ""); BPUSHED = true; }
      $("#boiler-detail").scrollTop = 0;
    } else {
      $("#boiler-detail").scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }
  function closeBoiler(fromHistory) {
    document.body.classList.remove("boiler-open");
    if (!wide()) { BSEL = null; remember("rcp-plant-boiler", null); }
    if (BPUSHED && !fromHistory) { BPUSHED = false; history.back(); }
    BPUSHED = false;
    if (PLANT) renderPlant();
  }
  window.addEventListener("popstate", function () { if (document.body.classList.contains("boiler-open")) closeBoiler(true); });
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && document.body.classList.contains("boiler-open") && $("#dlg").hidden) closeBoiler(false);
  });
  window.matchMedia("(min-width: 901px)").addEventListener("change", function () { document.body.classList.remove("boiler-open"); if (PLANT && current() === "plant") renderPlant(); });
  var VP = document.getElementById("view-plant");
  VP.addEventListener("toggle", function (ev) {
    var card = ev.target.closest("[data-boiler]");
    if (card && ev.target.tagName === "DETAILS" && ev.target.querySelector(".auto-q")) CTL_OPEN[card.getAttribute("data-boiler")] = ev.target.open;
  }, true);
  VP.addEventListener("input", function (ev) {
    if (!ev.target.classList.contains("auto-q")) return;
    var q = ev.target.value.toLowerCase();
    ev.target.parentNode.querySelectorAll("label.auto").forEach(function (l) { l.hidden = q && l.textContent.toLowerCase().indexOf(q) === -1; });
  });
  VP.addEventListener("click", function (ev) {
    var pt = ev.target.closest("[data-ptab]");
    if (pt) {
      ev.preventDefault();
      PTAB = pt.getAttribute("data-ptab"); remember("rcp-plant-tab", PTAB);
      if (document.body.classList.contains("boiler-open")) closeBoiler(false);
      window.scrollTo(0, 0);
      return renderPlant();
    }
    var bo = ev.target.closest("[data-bopen]");
    if (bo) return openBoiler(bo.getAttribute("data-bopen"));
    if (ev.target.closest("[data-bclose]")) return closeBoiler(false);
    var bt = ev.target.closest("[data-btab]");
    if (bt) { BTAB = bt.getAttribute("data-btab"); remember("rcp-plant-btab", BTAB); return renderDetail(); }
    var lm = ev.target.closest("#lead-mode [data-lead]");
    if (lm) {
      return post("api/lead_mode", { mode: lm.getAttribute("data-lead") }).then(function () {
        flash(lm.getAttribute("data-lead") === "estimated" ? "Paginile camerelor folosesc acum ora estimată" : "Paginile camerelor folosesc acum timpul fix");
        loadPlant();
      }).catch(function (e) { flash(e.message); });
    }
    var fb = ev.target.closest("[data-save-floors]");
    if (fb) {
      var fid = fb.getAttribute("data-save-floors"), flist = [];
      fb.parentNode.querySelectorAll("input[data-floor]:checked").forEach(function (i) { flist.push(i.getAttribute("data-floor")); });
      return post("api/plant/boilers/" + encodeURIComponent(fid), { floors: flist }).then(function () {
        flash("Etajele centralei au fost salvate; camerele fără alegere proprie se leagă de circuitul ei");
        loadPlant(null, fid);
      }).catch(function (e) { flash(e.message); });
    }
    var card = ev.target.closest("[data-boiler]");
    if (!card) return;
    var id = card.getAttribute("data-boiler");
    var b = CONTROL.boilers.filter(function (x) { return x.id === id; })[0];
    var modeBtn = ev.target.closest("button[data-mode]");
    if (modeBtn) {
      var mode = modeBtn.getAttribute("data-mode");
      if (mode === b.mode) return;
      var ask = mode === "thermostats" ? confirmBox("Trec camerele " + b.name + " pe termostatele lor?",
        "Add-on-ul nu mai comută circuitele și robinetele acestei centrale: termostatul fiecărei camere își comandă releul și cere căldură de la centrală. " +
        "Add-on-ul setează doar ținta termostatelor: ținta evenimentului de la ora de preîncălzire, apoi Eco-ul camerei (sau setările ei de după evenimente). " +
        "Ce schimbă cineva direct pe termostat rămâne așa. " +
        (b.takeover.length ? "Aceste automatizări vor fi oprite: " + b.takeover.join(", ") + "." : ""), "Trece pe termostate")
        : mode === "blocked" ? confirmBox("Blochezi " + b.name + " pentru mentenanță?",
        "Toate circuitele ei rămân oprite și termostatele camerelor ei sunt oprite, orice ar cere evenimentele, Eco, încălzirea manuală sau oaspeții. " +
        "Dacă cineva pornește centrala din panou sau un termostat de pe dispozitiv ori din Home Assistant, add-on-ul îl oprește din nou la următoarea verificare (în cel mult un minut) și te anunță. " +
        "La deblocare, fiecare cameră revine la evenimentul sau încălzirea manuală în curs, altfel la Eco sau la setările ei. " +
        "Paginile camerelor arată mesajul de mai jos, iar oaspeții nu mai pot schimba nimic. Antiînghețul rămâne doar alertă.",
        "Blochează", { value: b.message, placeholder: MAINT_DEFAULT })
        : mode !== "active" ? Promise.resolve(true) : confirmBox(
        "Lași add-on-ul să comande " + b.circuits.map(function (c) { return c.entity_id; }).join(", ") + "?",
        (b.takeover.length ? "Aceste automatizări vor fi oprite: " + b.takeover.join(", ") + ". " : "Nu e preluată nicio automatizare: verifică să nu comande nicio automatizare de-a ta aceste circuite. ") +
        "Configurează întâi blueprint-ul watchdog, ca automatizările să repornească dacă add-on-ul se oprește.", "Activează");
      ask.then(function (yes) {
        if (yes === false) return;
        var body = { mode: mode };
        if (mode === "blocked") body.message = yes;
        post("api/control/boilers/" + encodeURIComponent(id), body).then(function () {
          flash(b.name + ": " + (mode === "active" ? "add-on-ul comandă acum circuitul" : mode === "thermostats" ? "termostatele camerelor comandă centrala" :
            mode === "blocked" ? "blocată, circuitele rămân oprite" : "simulare, nu se comută nimic"));
          loadControl(id);
        }).catch(function (e) { flash(e.message); });
      });
      return;
    }
    var run = ev.target.closest("[data-test-run]");
    if (run) {
      var form = run.closest("details");
      var start = new Date(form.querySelector("[data-test-start]").value).getTime() / 1000;
      post("api/control/experiments/" + encodeURIComponent(run.getAttribute("data-test-run")), {
        start: start, rise: form.querySelector("[data-test-rise]").value, max_hours: form.querySelector("[data-test-max]").value,
        cool_hours: form.querySelector("[data-test-cool]").value
      }).then(function () { flash("Test programat"); loadControl(id); }).catch(function (e) { flash(e.message); });
      return;
    }
    var cancel = ev.target.closest("[data-test-cancel]");
    if (cancel) {
      post("api/control/experiments/" + encodeURIComponent(cancel.getAttribute("data-test-cancel")), { cancel: true })
        .then(function () { flash("Test anulat"); loadControl(id); }).catch(function (e) { flash(e.message); });
      return;
    }
    if (ev.target.closest("[data-save-message]")) {
      var msg = card.querySelector("[data-maint-msg]").value.trim();
      post("api/control/boilers/" + encodeURIComponent(id), { message: msg }).then(function () {
        flash(b.name + ": mesajul de mentenanță a fost salvat");
        loadControl(id);
      }).catch(function (e) { flash(e.message); });
      return;
    }
    if (ev.target.closest("[data-save-takeover]")) {
      var list = [];
      card.querySelectorAll("input[data-auto]:checked").forEach(function (i) { list.push(i.getAttribute("data-auto")); });
      post("api/control/boilers/" + encodeURIComponent(id), { takeover: list }).then(function () {
        flash(b.name + ": preia " + list.length + (list.length === 1 ? " automatizare" : " automatizări"));
        CTL_OPEN[id] = false;
        loadControl(id);
      }).catch(function (e) { flash(e.message); });
    }
  });

  // ------------------------------------------------------------ start estimates
  var CONF = { none: "nicio rulare", low: "puține rulări", medium: "câteva rulări", high: "multe rulări" };
  function hhmm(ts) { return new Date(ts * 1000).toLocaleTimeString("ro-RO", { hour: "2-digit", minute: "2-digit", timeZone: TZ }); }
  function day(ts) { return new Date(ts * 1000).toLocaleString("ro-RO", { weekday: "short", day: "numeric", hour: "2-digit", minute: "2-digit", timeZone: TZ }); }
  function sensorLabel(e) {
    var v = (PLANT.candidates.sensor_values || {})[e];
    return e + (v == null ? " · fără valoare" : " · " + num(v) + " °C");
  }
  function opt(value, label, selected) {
    return '<option value="' + esc(value) + '"' + (selected ? " selected" : "") + ">" + esc(label) + "</option>";
  }
  var FIELD_NAME = { boiler: "Centrală", circuit: "Circuit", valve: "Robinet", temperature: "Senzor", category: "Încălzire" };
  function guessTag(r, field) { return r.guessed.indexOf(field) !== -1 ? '<span class="guess">ghicit</span>' : ""; }
  function select(r, field, options) {
    return '<select data-room="' + esc(r.room_id) + '" data-field="' + field + '" aria-label="' + (FIELD_NAME[field] || field) + " " + esc(r.name) + '">' + options + "</select>" + guessTag(r, field);
  }
  // ------------------------------------------------------------ rooms: search, filter, collapsed rows
  // Each room is one summary row (name, comfort target, temperature now); its settings open in a second row.
  var LINK_FILTER = "running", LINK_Q = "", LINK_OPEN = {};
  try {
    LINK_FILTER = sessionStorage.getItem("rcp-plant-filter") || "running";
    LINK_Q = sessionStorage.getItem("rcp-plant-q") || "";
    LINK_OPEN = JSON.parse(sessionStorage.getItem("rcp-plant-open") || "{}");
  } catch (e) { /* ignore */ }
  $("#link-q").value = LINK_Q;
  function circuitOf(r) {
    for (var i = 0; i < PLANT.boilers.length; i++) {
      var c = PLANT.boilers[i].circuits.filter(function (x) { return x.entity_id === r.circuit; })[0];
      if (c) return { boiler: PLANT.boilers[i], circuit: c };
    }
    return null;
  }
  function running(r) {
    if (r.thermostat_heating != null) return r.thermostat_heating;  // thermostats mode: the circuit is always on
    var c = r.circuit && circuitOf(r); return !!(c && c.circuit.open);
  }
  var LINK_TESTS = {
    running: running,
    all: function () { return true; },
    unlinked: function (r) { return r.category !== "none" && !r.circuit; },
    issues: function (r) { return (r.issues || []).length > 0; }
  };
  function linkHaystack(r) {
    var c = r.circuit && circuitOf(r);
    return fold([r.name, r.subtitle, r.room_id, r.circuit, r.valve, r.temperature, CATEGORY[r.category],
      c && c.boiler.name, c && c.circuit.name].join(" "));
  }
  function fold(v) { return String(v == null ? "" : v).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase(); }
  function renderLinks(force) {
    if (!LINK_TESTS[LINK_FILTER]) LINK_FILTER = "running";
    var words = fold(LINK_Q).split(/\s+/).filter(Boolean);
    var shown = PLANT.rooms.filter(function (r) {
      if (!LINK_TESTS[LINK_FILTER](r)) return false;
      var h = linkHaystack(r);
      return words.every(function (w) { return h.indexOf(w) !== -1; });
    });
    var empty = LINK_FILTER === "running" && !words.length
      ? 'Niciun circuit nu încălzește acum. <button type="button" class="small" data-lf="all">Arată toate camerele</button>'
      : 'Nicio cameră nu se potrivește. <button type="button" class="small" data-link-clear>Șterge căutarea și filtrul</button>';
    Live.list($("#links tbody"), shown.map(linkRows).join("") || '<tr class="nomatch"><td colspan="4">' + empty + "</td></tr>",
      force ? [force, force + ":settings"] : null);
    labelCells($("#links"));
    document.querySelectorAll("#link-chips button[data-lf]").forEach(function (b) {
      var f = b.getAttribute("data-lf");
      if (!b.hasAttribute("data-label")) b.setAttribute("data-label", b.textContent);
      b.classList.toggle("on", f === LINK_FILTER);
      Live.html(b, esc(b.getAttribute("data-label")) + (f === "all" ? "" : "<b>" + PLANT.rooms.filter(LINK_TESTS[f]).length + "</b>"));
    });
    $("#link-count").textContent = shown.length === PLANT.rooms.length ? PLANT.rooms.length + " camere"
      : shown.length + " din " + PLANT.rooms.length + " camere";
  }
  function targetText(r) {
    if (r.category === "none") return '<span class="muted">nu se încălzește</span>';
    if (r.category === "frost") return '<span class="muted">doar Eco</span>';
    return r.comfort != null ? "<b>" + num(r.comfort) + " °C</b>" : num(PLANT.default_target) + ' °C <span class="muted">implicit</span>';
  }
  function linkRows(r) {
    var open = !!LINK_OPEN[r.room_id], heat = running(r);
    var issues = (r.issues || []).map(function (i) { return '<span class="issue">' + esc(ISSUE[i] || i.replace(/_/g, " ")) + "</span>"; }).join(" ");
    var c = r.circuit && circuitOf(r);
    var summary = '<tr data-key="' + esc(r.room_id) + '" class="lsum' + (open ? " open" : "") + (heat ? " heating" : "") + '">' +
      '<td class="lname"><b>' + esc(r.name) + "</b>" + (heat ? ' <span class="heat-on" title="' + (r.thermostat_heating != null ? "Termostatul încălzește" : "Circuitul încălzește") + '">●</span>' : "") +
        '<div class="muted">' + esc(r.subtitle || "") + (c ? (r.subtitle ? " · " : "") + esc(c.circuit.name) : "") + "</div>" + issues + "</td>" +
      '<td class="mono">' + targetText(r) + "</td>" +
      '<td class="mono">' + (r.temp_now == null ? '<span class="muted">–</span>' : "<b" + (r.below_frost ? ' class="cold" title="Sub antiîngheț"' : "") + ">" + num(r.temp_now) + " °C</b>") + "</td>" +
      '<td class="lmore"><button type="button" class="small more" data-link-more="' + esc(r.room_id) + '" aria-expanded="' + open + '">' +
        (open ? "Mai puțin ▴" : "Setări ▾") + "</button></td></tr>";
    return summary + (open ? linkSettings(r) : "");
  }
  function linkSettings(r) {
    return '<tr data-key="' + esc(r.room_id) + ':settings" class="lset"><td colspan="4"><div class="lgrid">' + linkFields(r) +
      '<div class="mono muted lid">' + esc(r.room_id) + "</div></div></td></tr>";
  }
  // A room's boiler, circuit, valve, sensor, heating and comfort: here and on the room's page (Camere).
  function linkFields(r, noComfort) {
    var boilers = opt("", "–", !r.boiler) + PLANT.boilers.map(function (b) { return opt(b.id, b.name, b.id === r.boiler); }).join("");
    var circuits = opt("", "–", !r.circuit) + PLANT.boilers.filter(function (b) { return !r.boiler || b.id === r.boiler; })
      .map(function (b) { return b.circuits.map(function (c) { return opt(c.entity_id, (r.boiler ? "" : b.name + " · ") + circuitLabel(c), c.entity_id === r.circuit); }).join(""); }).join("");
    var valves = opt("", "Fără robinet", !r.valve) + PLANT.candidates.valves.map(function (e) { return opt(e, e, e === r.valve); }).join("");
    var sensorList = PLANT.candidates.sensors.slice();
    if (r.temperature && sensorList.indexOf(r.temperature) === -1) sensorList.unshift(r.temperature);
    var sensors = opt("", "–", !r.temperature) + sensorList.map(function (e) { return opt(e, sensorLabel(e), e === r.temperature); }).join("");
    var cats = Object.keys(CATEGORY).map(function (k) { return opt(k, CATEGORY[k], k === r.category); }).join("");
    function field(label, html) { return '<label class="lfield"><span>' + label + "</span>" + html + "</label>"; }
    return field("Centrală", select(r, "boiler", boilers)) +
      field("Circuit", select(r, "circuit", circuits)) +
      field("Robinet", select(r, "valve", valves) + (r.valve ? '<small class="muted">' + (r.valve_open ? "deschis" : "închis") + "</small>" : "")) +
      field("Senzor de temperatură", select(r, "temperature", sensors)) +
      field("Încălzire", select(r, "category", cats)) + (noComfort ? "" :
      field("Confort", '<span><input type="number" step="0.1" min="5" max="30" data-room="' + esc(r.room_id) + '" data-field="comfort" value="' +
        (r.comfort == null ? "" : r.comfort) + '" placeholder="' + num(PLANT.default_target) + '" aria-label="Confort ' + esc(r.name) + '"> °C</span>'));
  }
  // The room page (admin.js) shows and saves the same settings.
  window.Plant = {
    refresh: function () { return fetch("api/plant").then(json).then(function (p) { PLANT = p; return p; }); },
    room: function (id) { return PLANT ? PLANT.rooms.filter(function (x) { return x.room_id === id; })[0] || null : null; },
    fields: function (id) { var r = window.Plant.room(id); return r ? linkFields(r, true) : null; },  // comfort: under Temperaturi
    category: function (id) { var r = window.Plant.room(id); return r ? CATEGORY[r.category] : null; },
    circuitName: function (id) { var r = window.Plant.room(id), c = r && r.circuit && circuitOf(r); return c ? c.circuit.name : null; },
    defaultTarget: function () { return PLANT ? PLANT.default_target : null; },
    save: function (id, field, value) {
      var body = {};
      body[field] = value;
      return post("api/plant/rooms/" + encodeURIComponent(id), body).then(function (p) { PLANT = p; return p; });
    }
  };
  function saveLinkState() {
    try {
      sessionStorage.setItem("rcp-plant-filter", LINK_FILTER);
      sessionStorage.setItem("rcp-plant-q", LINK_Q);
      sessionStorage.setItem("rcp-plant-open", JSON.stringify(LINK_OPEN));
    } catch (e) { /* ignore */ }
  }
  $("#link-q").addEventListener("input", function () { LINK_Q = this.value; saveLinkState(); if (PLANT) renderLinks(); });
  $("#link-q").addEventListener("keydown", function (ev) { if (ev.key === "Escape") { this.value = ""; this.dispatchEvent(new Event("input")); } });
  document.getElementById("view-plant").addEventListener("click", function (ev) {
    var chip = ev.target.closest("button[data-lf]");
    if (chip) { LINK_FILTER = chip.getAttribute("data-lf"); saveLinkState(); return renderLinks(); }
    if (ev.target.closest("button[data-link-clear]")) {
      LINK_Q = ""; $("#link-q").value = ""; LINK_FILTER = "all"; saveLinkState(); return renderLinks();
    }
    var more = ev.target.closest("button[data-link-more]");
    if (more) {
      var id = more.getAttribute("data-link-more");
      if (LINK_OPEN[id]) delete LINK_OPEN[id]; else LINK_OPEN[id] = true;
      saveLinkState();
      renderLinks();
    }
  });
  $("#links").addEventListener("change", function (ev) {
    var el = ev.target.closest("[data-field]");
    if (!el) return;
    var body = {};
    body[el.getAttribute("data-field")] = el.value === "" ? null : el.value;
    post("api/plant/rooms/" + encodeURIComponent(el.getAttribute("data-room")), body).then(function (p) {
      PLANT = p;
      el.blur();
      renderPlant(el.getAttribute("data-room"));
    }).catch(function (e) { flash(roomName(el.getAttribute("data-room")) + ": " + e.message); loadPlant(el.getAttribute("data-room")); });
  });

  // ------------------------------------------------------------ heating log
  var TZ;
  function when(ts) { return new Date(ts * 1000).toLocaleString("ro-RO", { timeZone: TZ, dateStyle: "short", timeStyle: "short" }); }
  function minutes(m) {
    if (m == null) return "–";
    m = Math.round(m);
    return m >= 60 ? Math.floor(m / 60) + " h " + (m % 60) + " min" : m + " min";
  }
  function fillCircuitFilter() {
    var sel = $("#sess-circuit");
    if (!PLANT || sel.options.length > 1) return;
    PLANT.boilers.forEach(function (b) {
      b.circuits.forEach(function (c) { sel.insertAdjacentHTML("beforeend", opt(c.entity_id, b.name + " · " + circuitLabel(c), false)); });
    });
  }
  function loadSessions() {
    var c = $("#sess-circuit").value;
    return fetch("api/sessions?limit=300" + (c ? "&circuit=" + encodeURIComponent(c) : "")).then(function (r) { return r.json(); }).then(function (rows) {
      var boilerName = {};
      (PLANT ? PLANT.boilers : []).forEach(function (b) { boilerName[b.id] = b.name; });
      $("#sess-empty").hidden = rows.length > 0;
      $("#sess-count").textContent = rows.length + (rows.length === 1 ? " rând" : " rânduri");
      Live.list($("#sessions tbody"), rows.map(function (s) {
        return '<tr data-key="' + s.id + '"><td>' + when(s.start) + "</td>" +
          '<td class="kind-' + esc(s.kind) + '">' + (s.kind === "heat" ? "Încălzire" : "Răcire") + '<div class="muted">' + esc(END[s.end_reason] || (s.end_reason || "").replace(/_/g, " ")) + "</div></td>" +
          "<td>" + esc(boilerName[s.boiler] || s.boiler || "") + '<div class="mono muted">' + esc(s.circuit) + "</div></td>" +
          "<td>" + esc(s.room ? roomName(s.room) : "–") + "</td>" +
          "<td>" + minutes((s.end - s.start) / 60) + "</td>" +
          '<td class="mono">' + num(s.t_start) + " → " + num(s.t_end) + (s.target != null ? '<div class="muted">confort ' + num(s.target) + "</div>" : "") + "</td>" +
          '<td class="mono">' + num(s.outdoor) + " °C</td>" +
          '<td class="mono">' + (s.n_open_max == null ? "–" : s.n_open_max + " maxim · " + num(s.n_open_avg) + " medie") + "</td>" +
          "<td>" + minutes(s.dead_time_min) + "</td>" +
          '<td class="mono">' + (s.rate_c_per_h == null ? "–" : num(s.rate_c_per_h, 2) + " °C/h") + "</td>" +
          "<td>" + minutes(s.reached_min) + "</td>" +
          '<td class="mono">' + (s.tau_h == null ? "–" : num(s.tau_h) + " h") + "</td>" +
          '<td class="note"><input type="text" maxlength="200" value="' + esc(s.note || "") + '" data-session="' + s.id + '" aria-label="Notă"> <button type="button" class="small" data-save="' + s.id + '">Salvează</button>' +
          ' <button type="button" class="small" data-sess-chart="' + s.id + '" data-circuit="' + esc(s.circuit) + '" data-room="' + esc(s.room || "") + '" data-from="' + s.start + '" data-to="' + s.end + '">Grafic</button></td></tr>';
      }).join(""));
      labelCells($("#sessions"));
    });
  }
  function loadHistory() {
    return fetch("api/estimates/history?limit=100").then(function (r) { return r.json(); }).then(function (rows) {
      Live.list($("#est-history tbody"), rows.map(function (h) {
        var done = h.evaluated === 1;
        var warm = done && h.t_at_event != null && h.target != null && h.t_at_event >= h.target;
        var opened = !done ? '<span class="muted">după eveniment</span>' : h.opened_at ? hhmm(h.opened_at) : '<span class="muted">nu a pornit</span>';
        var atEvent = !done ? "–" : h.t_at_event == null ? "fără date" :
          '<span class="' + (warm ? "good" : "late") + '">' + num(h.t_at_event) + " °C</span> / " + num(h.target);
        return '<tr data-key="' + esc(h.circuit + "|" + h.event_start + "|" + (h.room || "")) + '"><td>' + esc(h.event_summary) + '<div class="muted">' + esc(day(h.event_start)) + "</div></td>" +
          "<td>" + esc(h.circuit) + '<div class="muted">' + esc(roomName(h.room)) + "</div></td>" +
          "<td><b>" + hhmm(h.est_start) + '</b><div class="muted">' + minutes(h.lead_min) + " · " + esc(CONF[h.confidence] || "") + "</div></td>" +
          "<td>" + hhmm(h.event_start - h.fixed_lead_min * 60) + '<div class="muted">' + minutes(h.fixed_lead_min) + "</div></td>" +
          "<td>" + opened + "</td><td class=\"mono\">" + atEvent + "</td>" +
          "<td>" + (!done ? "–" : h.reached_at ? hhmm(h.reached_at) : '<span class="late">nu a ajuns</span>') + "</td></tr>";
      }).join("") || '<tr><td colspan="7" class="muted">Încă nu există estimări.</td></tr>');
      labelCells($("#est-history"));
    });
  }
  $("#sess-circuit").addEventListener("change", loadSessions);
  $("#sess-reload").addEventListener("click", function () { loadSessions(); loadHistory(); });
  $("#sessions").addEventListener("click", function (ev) {
    var cb = ev.target.closest("button[data-sess-chart]");
    if (cb) {
      var tr = cb.closest("tr");
      if (tr.nextElementSibling && tr.nextElementSibling.classList.contains("chart-row")) { tr.nextElementSibling.remove(); return; }
      tr.insertAdjacentHTML("afterend", '<tr class="chart-row" data-attached><td colspan="13"><div class="chart-box"></div></td></tr>');
      var from = +cb.getAttribute("data-from"), to = +cb.getAttribute("data-to");
      chart(tr.nextElementSibling.querySelector(".chart-box"), cb.getAttribute("data-circuit"), cb.getAttribute("data-room"),
        from - 3600, Math.max(to + 3600, from + 7200));
      return;
    }
    var b = ev.target.closest("button[data-save]");
    if (!b) return;
    var id = b.getAttribute("data-save");
    var input = document.querySelector('#sessions input[data-session="' + id + '"]');
    post("api/sessions/" + id + "/note", { note: input.value }).then(function () { flash("Notă salvată"); })
      .catch(function (e) { flash(e.message); });
  });

  // ------------------------------------------------------------ chart
  // Room temperature and outdoor temperature as lines, the circuit's open periods as shaded bands.
  function series(key, from, to) {
    return fetch("api/samples?key=" + encodeURIComponent(key) + "&from=" + Math.floor(from) + "&to=" + Math.ceil(to))
      .then(function (r) { return r.json(); });
  }
  function chart(box, circuit, room, from, to) {
    box.innerHTML = '<p class="muted">Se încarcă…</p>';
    Promise.all([room ? series("room:" + room + ":temp", from, to) : Promise.resolve([]), series("outdoor", from, to),
      series("circuit:" + circuit + ":on", from, to)]).then(function (res) {
      var temp = res[0], out = res[1], on = res[2];
      if (!temp.length && !out.length && !on.length) { box.innerHTML = '<p class="muted">Încă nu există date în această perioadă.</p>'; return; }
      var W = Math.max(300, Math.min(760, box.clientWidth || 720)), H = W < 500 ? 200 : 220, L = 36, R = 10, T = 12, B = 26;
      var vals = temp.concat(out).map(function (p) { return p[1]; });
      var lo = Math.floor(Math.min.apply(null, vals.length ? vals : [0]) - 1), hi = Math.ceil(Math.max.apply(null, vals.length ? vals : [20]) + 1);
      function x(t) { return L + (Math.max(from, Math.min(to, t)) - from) / (to - from) * (W - L - R); }
      function y(v) { return T + (hi - v) / (hi - lo) * (H - T - B); }
      function path(pts) {
        var d = "", last = null;
        pts.forEach(function (p) {
          var px = x(p[0]).toFixed(1), py = y(p[1]).toFixed(1);
          d += (d ? (last != null ? "L" + px + " " + last + "L" : "L") : "M") + px + " " + py;  // step-hold
          last = py;
        });
        if (pts.length) d += "L" + x(to).toFixed(1) + " " + last;
        return d;
      }
      var bands = "";
      on.forEach(function (p, i) {
        if (p[1] !== 1) return;
        var end = i + 1 < on.length ? on[i + 1][0] : to;
        bands += '<rect class="c-on" x="' + x(p[0]).toFixed(1) + '" y="' + T + '" width="' + Math.max(1, x(end) - x(p[0])).toFixed(1) + '" height="' + (H - T - B) + '"/>';
      });
      var grid = "", step = Math.max(1, Math.round((hi - lo) / 5));
      for (var v = lo; v <= hi; v += step) grid += '<line class="c-grid" x1="' + L + '" x2="' + (W - R) + '" y1="' + y(v) + '" y2="' + y(v) + '"/><text class="c-lbl" x="' + (L - 6) + '" y="' + (y(v) + 4) + '" text-anchor="end">' + v + "°</text>";
      var hours = (to - from) / 3600, slots = Math.max(3, Math.floor((W - L - R) / 60));
      var every = [1, 2, 3, 4, 6, 12, 24].filter(function (h) { return hours / h <= slots; })[0] || 24, ticks = "";
      var t0 = Math.ceil(from / 3600) * 3600;
      for (var t = t0; t <= to; t += 3600) {
        if (((t / 3600) % every) !== 0) continue;
        ticks += '<text class="c-lbl" x="' + x(t) + '" y="' + (H - 8) + '" text-anchor="middle">' + hhmm(t) + "</text>";
      }
      box.innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '" class="chart" role="img" aria-label="Temperaturi și circuit">' + bands + grid + ticks +
        '<path class="c-out" d="' + path(out) + '"/><path class="c-room" d="' + path(temp) + '"/></svg>' +
        '<div class="legend"><span><i class="l-room"></i>' + esc(room ? roomName(room) : "fără cameră") + '</span><span><i class="l-out"></i>afară</span><span><i class="l-on"></i>circuit pornit</span></div>';
    }).catch(function (e) { box.innerHTML = '<p class="late">' + esc(e.message) + "</p>"; });
  }

  fetch("api/status").then(function (r) { return r.json(); }).then(function (s) { TZ = s.time_zone || undefined; }).catch(function () {});
  show();
  Live.every(10000, function () { return loadPlant(); }, function () { return current() === "plant"; });
  Live.every(30000, function () { return loadSessions().then(loadHistory); }, function () { return current() === "sessions"; });
})();
