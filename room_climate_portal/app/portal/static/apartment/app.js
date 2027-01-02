// Apartment thermostat page: target, modes (program, comfort, away, off), weekly program, child lock, gas.
(function () {
  "use strict";
  var I18N = {
    ro: {
      loading: "Se încarcă…", apartment: "Apartament", live: "Live", offline: "Se reconectează…", target: "Țintă", now: "Acum",
      heating: "Încălzește", idle: "La temperatură", off: "Oprit", unavailable: "Termostat indisponibil",
      m_program: "Program", m_comfort: "Confort", m_away: "Plecat", m_off: "Oprit", m_manual: "Manual", history: "Istoric",
      mode_now: "Acum:", mn_program: " · următoarea schimbare {next}", mn_temp: " · {t} °C", mn_until: " până {when}",
      prog_locked: "Programul săptămânal se folosește doar pe modul Program. Treci pe Program ca să-l modifici.", prog_use: "Treci pe Program",
      mf_program: "Urmează programul săptămânal. Următoarea schimbare: {next}.", mf_comfort: "Ține {t} °C până alegi altceva.",
      mf_away: "Ține {t} °C.", mf_away_until: "Ține {t} °C până {when}, apoi revine la program.", mf_off: "Termostatul e oprit. Protecția la îngheț rămâne activă ({t} °C).",
      mf_manual: "Temperatură fixă: {t} °C, reglată cu − / + (sau pe termostat). Rămâne așa până alegi alt mod.",
      away_temp: "Temperatura cât lipsiți", away_until: "Mă întorc pe (opțional)", away_hint: "La ora aleasă, termostatul revine singur la program.",
      away_start: "Pornește", cancel: "Renunță",
      gas: "Consum de gaz", today: "Azi", this_month: "Luna aceasta", cost_today: "Cost azi", cost_month: "Cost luna aceasta", pick_month: "Alege luna", gas_total: "Gaz în lună", cost_total: "Cost în lună",
      by_day: "Pe zile", day: "Zi", gas_col: "Gaz (kWh)", cost_col: "Cost (RON)", est_note: "* zi fără căldură măsurată: împărțită după ponderea lunii.",
      program: "Program săptămânal", saved_at: "pe termostat din {when}", copy_week: "Copiază la Lu–Vi", copy_weekend: "Copiază la weekend",
      copy_all: "Copiază la toate", undo_changes: "Anulează", save_program: "Salvează pe termostat",
      period: "Per. {n}", from: "De la",
      settings: "Setări", comfort_temp: "Temperatura Confort", comfort_help: "Folosită de butonul Confort.",
      child_lock: "Blocare taste", child_lock_help: "Butoanele termostatului nu mai răspund (copii).",
      frost: "Protecție la îngheț", frost_msg: "Sub {t} °C încălzirea pornește singură, chiar dacă termostatul e oprit. Pragul îl setează administratorul.",
      guard_title: "Protecție la îngheț activă. ", guard_msg: "Apartamentul a scăzut sub {t} °C, așa că încălzirea a pornit. Se oprește din nou când e cald.",
      view_only: "Doar vizualizare: setările nu pot fi schimbate de aici.",
      pin_title: "Introduceți PIN-ul", pin_body: "PIN-ul apartamentului vă este dat de administrator.", pin_submit: "Deschide",
      wrong_pin: "PIN greșit. Mai aveți {n} încercări.", locked: "Prea multe încercări. Reîncercați în {m} min.",
      invalid_title: "Cod invalid", invalid_body: "Codul nu mai este valabil. Cereți administratorului codul nou.",
      suspended_title: "Acces suspendat", suspended_body: "Accesul la termostatul apartamentului este suspendat. Contactați administratorul.",
      saved: "Salvat", prog_saved: "Programul a fost salvat pe termostat", err: "Nu s-a putut salva.", err_rate: "Prea repede, încercați din nou peste câteva secunde.",
      err_offline: "Fără conexiune.", unsaved: "Modificări nesalvate",
      days: ["Lu", "Ma", "Mi", "Jo", "Vi", "Sâ", "Du"], days_long: ["luni", "marți", "miercuri", "joi", "vineri", "sâmbătă", "duminică"]
    },
    en: {
      loading: "Loading…", apartment: "Apartment", live: "Live", offline: "Reconnecting…", target: "Target", now: "Now",
      heating: "Heating", idle: "At temperature", off: "Off", unavailable: "Thermostat unavailable",
      m_program: "Program", m_comfort: "Comfort", m_away: "Away", m_off: "Off", m_manual: "Manual", history: "History",
      mode_now: "Now:", mn_program: " · next change {next}", mn_temp: " · {t} °C", mn_until: " until {when}",
      prog_locked: "The weekly program is used only in Program mode. Switch to Program to edit it.", prog_use: "Switch to Program",
      mf_program: "Following the weekly program. Next change: {next}.", mf_comfort: "Keeps {t} °C until you choose otherwise.",
      mf_away: "Keeps {t} °C.", mf_away_until: "Keeps {t} °C until {when}, then back to the program.", mf_off: "The thermostat is off. Frost protection stays on ({t} °C).",
      mf_manual: "Fixed temperature: {t} °C, set with − / + (or on the thermostat). Stays until you choose another mode.",
      away_temp: "Temperature while away", away_until: "Back on (optional)", away_hint: "At that time the thermostat goes back to the program by itself.",
      away_start: "Start", cancel: "Cancel",
      gas: "Gas consumption", today: "Today", this_month: "This month", cost_today: "Cost today", cost_month: "Cost this month", pick_month: "Choose the month", gas_total: "Gas in the month", cost_total: "Cost in the month",
      by_day: "By day", day: "Day", gas_col: "Gas (kWh)", cost_col: "Cost (RON)", est_note: "* day without metered heat: shared like the month.",
      program: "Weekly program", saved_at: "on the thermostat since {when}", copy_week: "Copy to Mon–Fri", copy_weekend: "Copy to weekend",
      copy_all: "Copy to all", undo_changes: "Undo", save_program: "Save to thermostat",
      period: "P{n}", from: "From",
      settings: "Settings", comfort_temp: "Comfort temperature", comfort_help: "Used by the Comfort button.",
      child_lock: "Key lock", child_lock_help: "The thermostat's buttons stop responding (children).",
      frost: "Frost protection", frost_msg: "Below {t} °C the heating starts by itself, even when the thermostat is off. The administrator sets this point.",
      guard_title: "Frost protection on. ", guard_msg: "The apartment fell below {t} °C, so the heating started. It turns off again once warm.",
      view_only: "View only: settings cannot be changed here.",
      pin_title: "Enter the PIN", pin_body: "The apartment's PIN is given by the administrator.", pin_submit: "Open",
      wrong_pin: "Wrong PIN. {n} attempts left.", locked: "Too many attempts. Try again in {m} min.",
      invalid_title: "Invalid code", invalid_body: "This code is no longer valid. Ask the administrator for the new one.",
      suspended_title: "Access suspended", suspended_body: "Access to the apartment's thermostat is suspended. Please contact the administrator.",
      saved: "Saved", prog_saved: "The program was saved on the thermostat", err: "Could not save.", err_rate: "Too fast, try again in a few seconds.",
      err_offline: "No connection.", unsaved: "Unsaved changes",
      days: ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"], days_long: ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    }
  };
  var root = document.documentElement, base = root.getAttribute("data-base") || "";
  var token = location.pathname.split("/ap/")[1] ? location.pathname.split("/ap/")[1].split("/")[0] : "";
  var api = base + "/ap/api/" + encodeURIComponent(token);
  var lang = root.getAttribute("data-default-lang") || "ro";
  try { lang = localStorage.getItem("rcp-lang") || lang; } catch (e) { /* private mode */ }
  var apt = null, es = null, pending = null, sendTimer = null, day = todayIndex(), draft = null, awayTemp = null, toastTimer;

  function $(id) { return document.getElementById(id); }
  function t(k, v) {
    var s = (I18N[lang] || I18N.ro)[k];
    if (s == null) s = I18N.ro[k] || k;
    if (typeof s === "string" && v) Object.keys(v).forEach(function (n) { s = s.split("{" + n + "}").join(v[n]); });
    return s;
  }
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function fmt(v) { return v == null ? "–" : (Math.round(v * 10) / 10).toLocaleString(lang === "ro" ? "ro-RO" : "en-GB", { minimumFractionDigits: 1, maximumFractionDigits: 1 }); }
  function money(v) { return v == null ? "–" : v.toLocaleString(lang === "ro" ? "ro-RO" : "en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }
  function tz() { return (apt && apt.time_zone) || undefined; }
  function todayIndex() { var d = new Date().getDay(); return (d + 6) % 7; }
  function when(iso) { return new Date(iso).toLocaleString(lang === "ro" ? "ro-RO" : "en-GB", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: tz() }); }
  function show(v) { ["loading", "control", "pin", "message"].forEach(function (n) { $("view-" + n).hidden = n !== v; }); }
  function toast(msg, isErr) {
    var el = $("toast");
    $("toast-text").textContent = msg;
    el.classList.toggle("err", !!isErr);
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.hidden = true; }, 4000);
  }
  function applyText() {
    root.lang = lang;
    document.querySelectorAll("[data-i18n]").forEach(function (el) { el.textContent = t(el.getAttribute("data-i18n")); });
    document.querySelectorAll(".lang b").forEach(function (b) { b.classList.toggle("on", b.getAttribute("data-lang") === lang); });
  }

  // ------------------------------------------------------------------ dial
  var CX = 125, CY = 127.3, R = 100, A0 = 148.2, SWEEP = 243.6;
  function pt(deg) { var r = deg * Math.PI / 180; return [CX + R * Math.cos(r), CY + R * Math.sin(r)]; }
  function renderDial(value) {
    var frac = value == null ? 0 : Math.min(1, Math.max(0, (value - apt.min) / (apt.max - apt.min)));
    var a = A0 + SWEEP * frac, s = pt(A0), e = pt(a);
    $("dial-arc").setAttribute("d", frac <= 0.001 ? "" : "M " + s[0].toFixed(1) + " " + s[1].toFixed(1) + " A 100 100 0 " + (SWEEP * frac > 180 ? 1 : 0) + " 1 " + e[0].toFixed(1) + " " + e[1].toFixed(1));
    $("dial-knob").setAttribute("cx", e[0].toFixed(1));
    $("dial-knob").setAttribute("cy", e[1].toFixed(1));
    $("dial-min").textContent = fmt(apt.min) + "°";
    $("dial-max").textContent = fmt(apt.max) + "°";
  }

  // The program period running now and the next start, from the stored program.
  function nextChange() {
    var p = apt.program;
    if (!p) return null;
    var now = new Date(), d = todayIndex(), mins = now.getHours() * 60 + now.getMinutes();
    for (var k = 0; k < 8; k++) {
      var di = (d + k) % 7;
      for (var i = 0; i < p[di].length; i++) {
        var hm = p[di][i][0].split(":"), m = +hm[0] * 60 + +hm[1];
        if (k > 0 || m > mins) return (k === 0 ? "" : t("days_long")[di] + " ") + p[di][i][0] + " → " + fmt(p[di][i][1]) + " °C";
      }
    }
    return null;
  }

  function render() {
    if (!apt) return;
    applyText();
    $("apt-name").textContent = apt.name;
    document.title = apt.name;
    var ro = apt.view_only, usable = apt.available && apt.connected && !ro;
    $("viewonly").hidden = !ro;
    $("live").classList.toggle("off", !apt.connected);
    $("live").querySelector("span").textContent = apt.connected ? t("live") : t("offline");
    var shown = pending != null ? pending : apt.target;
    $("target").textContent = apt.hvac_mode === "off" ? "–" : fmt(shown);
    $("current").textContent = apt.current == null ? "–" : fmt(apt.current) + " °C";
    renderDial(apt.hvac_mode === "off" ? null : shown);
    $("dial-card").classList.toggle("is-heating", apt.heating);
    $("action").textContent = !apt.available ? t("unavailable") : apt.hvac_mode === "off" ? t("off") : apt.heating ? t("heating") : t("idle");
    $("action").className = "state" + (apt.heating ? " heating" : "");
    $("minus").hidden = $("plus").hidden = ro;
    $("minus").disabled = !usable || shown <= apt.min;
    $("plus").disabled = !usable || shown >= apt.max;
    document.querySelectorAll("#modes [data-mode]").forEach(function (b) {
      var m = b.getAttribute("data-mode");
      b.classList.toggle("on", apt.mode === m);
      b.setAttribute("aria-pressed", apt.mode === m ? "true" : "false");
      b.disabled = !usable;
    });
    // The mode in use, always named: Manual has no button of its own.
    var mode = MODE_KEYS.indexOf(apt.mode) === -1 ? "manual" : apt.mode;
    $("mode-now").className = "amode-now m-" + mode;
    $("mode-now-name").textContent = t("m_" + mode);
    var det = "";
    if (mode === "program") det = nextChange() ? t("mn_program", { next: nextChange() }) : "";
    else if (mode === "comfort") det = t("mn_temp", { t: fmt(apt.comfort_temp) });
    else if (mode === "away") det = t("mn_temp", { t: fmt(apt.away_temp) }) + (apt.away_until ? t("mn_until", { when: when(apt.away_until) }) : "");
    else if (mode === "manual") det = t("mn_temp", { t: fmt(apt.target) });
    $("mode-now-detail").textContent = det;
    $("m-comfort-sub").textContent = fmt(apt.comfort_temp) + "°";
    $("m-away-sub").textContent = fmt(apt.away_temp) + "°";
    $("m-manual-sub").textContent = fmt(apt.manual_temp) + "°";
    $("m-program-sub").textContent = "";
    $("m-off-sub").textContent = "";
    var foot = "";
    if (apt.mode === "program") foot = t("mf_program", { next: nextChange() || "–" });
    else if (apt.mode === "comfort") foot = t("mf_comfort", { t: fmt(apt.comfort_temp) });
    else if (apt.mode === "away") foot = apt.away_until ? t("mf_away_until", { t: fmt(apt.away_temp), when: when(apt.away_until) }) : t("mf_away", { t: fmt(apt.away_temp) });
    else if (apt.mode === "off") foot = t("mf_off", { t: fmt(apt.frost_temp) });
    else foot = t("mf_manual", { t: fmt(apt.target) });
    $("mode-foot").textContent = foot;
    $("guard").hidden = !apt.guard;
    $("guard-msg").textContent = t("guard_msg", { t: fmt(apt.frost_temp) });
    var g = apt.gas;
    $("gas").hidden = !g;
    if (g) {
      $("gas-today").textContent = g.today ? fmt(g.today.value) + " " + g.today.unit : "–";
      $("gas-month").textContent = g.month ? fmt(g.month.value) + " " + g.month.unit : "–";
      $("cost").hidden = !(g.cost_today || g.cost_month);
      $("cost-today").textContent = g.cost_today ? money(g.cost_today.value) + " " + g.cost_today.unit : "–";
      $("cost-month").textContent = g.cost_month ? money(g.cost_month.value) + " " + g.cost_month.unit : "–";
      if (g.months && !bill.asked) loadBill(null);
    }
    $("prog-at").textContent = apt.program_at ? t("saved_at", { when: when(apt.program_at) }) : "";
    renderProgram();
    $("set-sec").hidden = $("settings").hidden = false;
    $("comfort-temp").textContent = fmt(apt.comfort_temp) + " °C";
    $("lock").setAttribute("aria-checked", apt.child_lock ? "true" : "false");
    $("lock").disabled = !usable;
    document.querySelectorAll("#settings [data-step]").forEach(function (b) { b.disabled = !usable; });
    $("frost-msg").textContent = t("frost_msg", { t: fmt(apt.frost_temp) });
    if (awayTemp == null) awayTemp = apt.away_temp;
    $("away-temp").textContent = fmt(awayTemp) + " °C";
  }

  // ------------------------------------------------------------------ program editor
  var MODE_KEYS = ["program", "manual", "comfort", "away", "off"];
  function program() { return draft || apt.program; }
  function renderProgram() {
    var p = program(), names = t("days");
    $("days").innerHTML = names.map(function (n, i) {
      return '<button type="button" role="tab" data-day="' + i + '" aria-selected="' + (i === day) + '"' + (i === day ? ' class="on"' : "") + ">" + esc(n) + "</button>";
    }).join("");
    // The program can be changed only while the thermostat follows it (mode Program).
    var locked = apt.mode !== "program";
    $("prog-lock").hidden = !locked || apt.view_only;
    $("prog-use").disabled = !(apt.available && apt.connected);
    $("prog").classList.toggle("locked", locked);
    var ro = apt.view_only || locked;
    var rows = p[day].map(function (row, i) {
      return '<div class="prow"><span class="pn">' + esc(t("period", { n: i + 1 })) + "</span>" +
        '<input type="time" data-time="' + i + '" value="' + esc(row[0]) + '" aria-label="' + esc(t("from")) + '"' + (ro ? " disabled" : "") + ">" +
        '<span class="stepper"><button type="button" data-pstep="' + i + ':-1"' + (ro ? " disabled" : "") + '>−</button><b>' + fmt(row[1]) + '°</b><button type="button" data-pstep="' + i + ':1"' + (ro ? " disabled" : "") + ">+</button></span></div>";
    }).join("");
    if ($("periods").getAttribute("data-html") !== rows) {  // keep a time field being edited
      $("periods").innerHTML = rows;
      $("periods").setAttribute("data-html", rows);
    }
    document.querySelectorAll("#prog .copy button, #prog-save, #prog-reset").forEach(function (b) { b.disabled = ro; });
    $("prog-save").disabled = ro || !draft;
    $("prog-reset").disabled = ro || !draft;
    $("prog-sec").querySelector("h2").textContent = t("program") + (draft ? " · " + t("unsaved") : "");
  }
  function editable() { if (!draft) draft = JSON.parse(JSON.stringify(apt.program)); return draft; }
  $("days").addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-day]");
    if (b) { day = +b.getAttribute("data-day"); renderProgram(); }
  });
  $("periods").addEventListener("change", function (ev) {
    var i = ev.target.getAttribute("data-time");
    if (i == null || !ev.target.value) return;
    editable()[day][+i][0] = ev.target.value;
    renderProgram();
  });
  $("periods").addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-pstep]");
    if (!b) return;
    var parts = b.getAttribute("data-pstep").split(":"), row = editable()[day][+parts[0]];
    row[1] = Math.min(apt.max, Math.max(apt.min, Math.round((row[1] + 0.5 * +parts[1]) * 2) / 2));
    renderProgram();
  });
  $("prog").addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-copy]");
    if (!b) return;
    var p = editable(), src = JSON.stringify(p[day]), which = b.getAttribute("data-copy");
    var to = which === "week" ? [0, 1, 2, 3, 4] : which === "weekend" ? [5, 6] : [0, 1, 2, 3, 4, 5, 6];
    to.forEach(function (d) { p[d] = JSON.parse(src); });
    renderProgram();
  });
  $("prog-use").addEventListener("click", function () {
    act({ action: "mode", mode: "program" }).then(function (res) { if (!res.ok) toast(errText(res), true); else toast(t("saved")); render(); });
  });
  $("prog-reset").addEventListener("click", function () { draft = null; $("prog-err").textContent = ""; renderProgram(); });
  $("prog-save").addEventListener("click", function () {
    $("prog-err").textContent = "";
    act({ action: "program", program: draft }).then(function (res) {
      if (res.ok) { draft = null; toast(t("prog_saved")); render(); }
      else $("prog-err").textContent = errText(res);
    });
  });

  // ------------------------------------------------------------------ actions
  function post(path, body) {
    return fetch(api + path, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      credentials: "same-origin", cache: "no-store"
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (b) { return { ok: r.ok, status: r.status, body: b }; });
    }).catch(function () { return { ok: false, status: 0, body: {} }; });
  }
  function errText(res) {
    if (res.status === 0) return t("err_offline");
    if (res.status === 429) return t("err_rate");
    return (res.body && res.body.message) || t("err");
  }
  function act(body) {
    return post("/action", body).then(function (res) {
      if (res.ok && res.body.apartment) { apt = res.body.apartment; }
      else if (res.status === 401 || res.status === 403) load();
      return res;
    });
  }
  function step(dir) {
    var base0 = pending != null ? pending : (apt.target != null ? apt.target : apt.comfort_temp);
    pending = Math.min(apt.max, Math.max(apt.min, Math.round((base0 + 0.5 * dir) * 2) / 2));
    render();
    clearTimeout(sendTimer);
    sendTimer = setTimeout(function () {
      var v = pending;
      act({ action: "temperature", temperature: v }).then(function (res) {
        pending = null;
        if (!res.ok) toast(errText(res), true);
        render();
      });
    }, 700);
  }
  $("minus").addEventListener("click", function () { step(-1); });
  $("plus").addEventListener("click", function () { step(1); });
  $("modes").addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-mode]");
    if (!b || b.disabled) return;
    var m = b.getAttribute("data-mode");
    if (m === "away") { $("away-form").hidden = false; awayTemp = apt.away_temp; render(); return; }
    $("away-form").hidden = true;
    act({ action: "mode", mode: m }).then(function (res) { if (!res.ok) toast(errText(res), true); else toast(t("saved")); render(); });
  });
  $("away-cancel").addEventListener("click", function () { $("away-form").hidden = true; });
  $("away-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var until = $("away-until").value || null;
    act({ action: "mode", mode: "away", temperature: awayTemp, until: until }).then(function (res) {
      if (res.ok) { $("away-form").hidden = true; toast(t("saved")); } else toast(errText(res), true);
      render();
    });
  });
  document.addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-step]");
    if (!b || b.disabled) return;
    var parts = b.getAttribute("data-step").split(":"), dir = +parts[1];
    if (parts[0] === "away") {
      awayTemp = Math.min(apt.max, Math.max(apt.min, Math.round((awayTemp + 0.5 * dir) * 2) / 2));
      $("away-temp").textContent = fmt(awayTemp) + " °C";
    } else if (parts[0] === "comfort") {
      var v = Math.min(apt.max, Math.max(apt.min, Math.round((apt.comfort_temp + 0.5 * dir) * 2) / 2));
      act({ action: "presets", comfort_temp: v }).then(function (res) { if (!res.ok) toast(errText(res), true); render(); });
    }
  });
  $("lock").addEventListener("click", function () {
    act({ action: "child_lock", value: !apt.child_lock }).then(function (res) { if (!res.ok) toast(errText(res), true); else toast(t("saved")); render(); });
  });

  // ------------------------------------------------------------------ loading
  function message(kind, data) {
    if (es) { es.close(); es = null; }
    applyText();
    $("msg-title").textContent = t(kind + "_title");
    $("msg-body").textContent = t(kind + "_body");
    $("msg-box").hidden = !(data && data.help_text);
    $("help-text").textContent = (data && data.help_text) || "";
    show("message");
  }
  function load() {
    if (!token) return message("invalid");
    fetch(api, { cache: "no-store", credentials: "same-origin" }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (b) { return { status: r.status, body: b }; });
    }).then(function (res) {
      if (res.status === 200) { apt = res.body; show("control"); render(); stream(); history(); return; }
      if (res.status === 401) { applyText(); $("pin-name").textContent = res.body.name || ""; show("pin"); $("pin-input").focus(); return; }
      if (res.status === 403 && res.body.error === "suspended") return message("suspended");
      if (res.status === 503) { setTimeout(load, 5000); return; }
      message("invalid", res.body);
    }).catch(function () { setTimeout(load, 5000); });
  }
  // Temperature history (history.js), drawn once; again when the language changes.
  var histLang = null;
  // Gas and cost of a chosen month (the residents can look back at earlier months).
  var bill = { asked: false, data: null, month: null };
  function monthName(m) {
    var p = m.split("-");
    return new Date(+p[0], +p[1] - 1, 1).toLocaleDateString(lang === "ro" ? "ro-RO" : "en-GB", { month: "long", year: "numeric" });
  }
  function loadBill(month) {
    bill.asked = true;
    fetch(api + "/billing" + (month ? "?month=" + encodeURIComponent(month) : ""), { cache: "no-store", credentials: "same-origin" })
      .then(function (r) { return r.json().then(function (b) { if (!r.ok) throw new Error(b.message || r.status); return b; }); })
      .then(function (d) { bill.data = d; bill.month = d.month; renderBill(); })
      .catch(function () { /* keep the live figures */ });
  }
  function renderBill() {
    var d = bill.data;
    if (!d) return;
    var pick = $("gas-pick");
    pick.innerHTML = d.months.map(function (m) { return '<option value="' + esc(m) + '"' + (m === d.month ? " selected" : "") + ">" + esc(monthName(m)) + "</option>"; }).join("");
    pick.hidden = d.months.length < 2;
    pick.setAttribute("aria-label", t("pick_month"));
    var past = d.month !== d.current;
    $("gas-live").hidden = past;
    $("gas-past").hidden = !past;
    $("past-gas").textContent = fmt(d.gas_kwh) + " kWh";
    $("past-cost").textContent = money(d.cost) + " RON";
    $("gas-days-box").hidden = !d.days.length;
    $("gas-days").innerHTML = d.days.map(function (x) {
      return "<tr><td>" + esc(x.day.slice(8)) + "." + esc(x.day.slice(5, 7)) + (x.estimated ? " *" : "") + "</td><td>" + fmt(x.gas_kwh) + "</td><td>" + money(x.cost) + "</td></tr>";
    }).join("");
    $("gas-note").textContent = d.estimated_days ? t("est_note") : "";
  }
  $("gas-pick").addEventListener("change", function (ev) { loadBill(ev.target.value); });
  function history() {
    if (!window.AptHistory || histLang === lang) return;
    histLang = lang;
    window.AptHistory.mount($("hist"), function (start, end) {
      return fetch(api + "/history?start=" + encodeURIComponent(start) + "&end=" + encodeURIComponent(end), { cache: "no-store", credentials: "same-origin" })
        .then(function (r) { return r.json().then(function (b) { if (!r.ok) throw new Error(b.message || r.status); return b; }); });
    }, lang);
  }
  function stream() {
    if (es) es.close();
    es = new EventSource(api + "/stream", { withCredentials: true });
    es.onmessage = function (e) {
      var msg = JSON.parse(e.data);
      if (msg.type === "apartment") { apt = msg.apartment; render(); }
      else if (msg.type === "reload" || msg.type === "revoked") { es.close(); es = null; load(); }
    };
    es.onerror = function () {
      if (apt) { apt.connected = false; render(); }
      if (es && es.readyState === 2) { es = null; setTimeout(load, 4000); }
    };
  }
  $("pin-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    post("/pin", { pin: $("pin-input").value }).then(function (res) {
      if (res.ok) { $("pin-input").value = ""; $("pin-err").textContent = ""; load(); return; }
      if (res.status === 429) $("pin-err").textContent = t("locked", { m: Math.ceil((res.body.retry_after || 60) / 60) });
      else $("pin-err").textContent = t("wrong_pin", { n: res.body.attempts_left == null ? "?" : res.body.attempts_left });
    });
  });
  document.querySelectorAll("[data-lang-btn]").forEach(function (b) {
    b.addEventListener("click", function () {
      lang = lang === "ro" ? "en" : "ro";
      try { localStorage.setItem("rcp-lang", lang); } catch (e) { /* ignore */ }
      if (apt) { render(); history(); renderBill(); } else applyText();
    });
  });
  document.addEventListener("visibilitychange", function () { if (!document.hidden && apt && !es) load(); });
  setInterval(function () { if (apt) render(); }, 60000);
  applyText();
  load();
})();
