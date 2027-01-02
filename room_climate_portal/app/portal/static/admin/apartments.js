(function () {
  "use strict";
  // The Apartamente view of the admin page (#apartments): the residents' thermostats, their codes, PINs,
  // access, frost point, gas sensors and weekly program. Apart from the building's heating.
  function $(s) { return document.querySelector(s); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function num(v) { return v == null ? "–" : Number(v).toFixed(1).replace(".", ","); }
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
  function ask(title, text, okLabel, input) {
    return new Promise(function (resolve) {
      var d = $("#dlg"), ok = $("#dlg-ok"), form = $("#dlg-form"), field = $("#dlg-input");
      $("#dlg-title").textContent = title;
      $("#dlg-text").textContent = text;
      $("#dlg-err").textContent = "";
      field.hidden = !input;
      if (input) {
        field.type = input.type || "text";
        field.classList.toggle("text", input.type !== "password");
        field.maxLength = input.maxLength || 64;
        field.inputMode = input.numeric ? "numeric" : "text";
        field.value = input.value || "";
        field.placeholder = input.placeholder || "";
        setTimeout(function () { field.focus(); }, 0);
      }
      ok.textContent = okLabel;
      ok.className = input ? "primary" : "danger";
      d.hidden = false;
      function done(v) {
        d.hidden = true; form.onsubmit = null; $("#dlg-cancel").onclick = null;
        field.maxLength = 8; field.placeholder = "PIN"; field.type = "password"; field.classList.remove("text");
        resolve(v);
      }
      $("#dlg-cancel").onclick = function () { done(false); };
      form.onsubmit = function (ev) { ev.preventDefault(); done(input ? field.value.trim() : true); };
    });
  }

  var DATA = null, LOGS = {}, OPEN = {}, DIRTY = false, DAYS = ["Luni", "Marți", "Miercuri", "Joi", "Vineri", "Sâmbătă", "Duminică"];
  var MODE = { program: "Program", comfort: "Confort", away: "Plecat", off: "Oprit", manual: "Manual" };
  var ACCESS = [["on", "Activ"], ["view", "Doar vizualizare"], ["off", "Suspendat"]];

  function visible() { return !$("#view-apartments").hidden; }
  function load() {
    return fetch("api/apartments").then(function (r) { return r.json(); }).then(function (d) {
      DATA = d;
      render();
      d.apartments.forEach(function (a) {
        fetch("api/audit?limit=15&room=" + encodeURIComponent("ap:" + a.id)).then(function (r) { return r.json(); })
          .then(function (rows) { LOGS[a.id] = rows; var el = document.querySelector('[data-log="' + a.id + '"]'); if (el) el.innerHTML = logHtml(rows); });
      });
    }).catch(function () { /* next refresh */ });
  }

  function options(list, value, empty) {
    return (empty ? '<option value="">' + esc(empty) + "</option>" : "") + list.map(function (e) {
      return '<option value="' + esc(e.entity_id) + '"' + (e.entity_id === value ? " selected" : "") + ">" + esc(e.name) +
        (e.unit ? " (" + esc(e.unit) + ")" : "") + " · " + esc(e.entity_id) + "</option>";
    }).join("");
  }
  function stateLine(a) {
    if (!a.available) return '<span class="late">Termostat indisponibil</span>';
    return "<b>" + num(a.current) + " °C</b> în apartament · " + (a.hvac_mode === "off" ? "oprit" : "țintă " + num(a.target) + " °C") +
      " · " + esc(MODE[a.mode] || a.mode) + (a.heating ? ' · <span class="kind-heat">încălzește</span>' : "") +
      (a.guard ? ' · <span class="late">protecție îngheț activă</span>' : "");
  }
  function gasLine(a) {
    var g = a.gas || {}, f = function (x) { return x ? num(x.value) + " " + esc(x.unit) : "–"; };
    return "Azi " + f(g.today) + " · luna aceasta " + f(g.month) + "<br>Cost azi " + f(g.cost_today) + " · luna aceasta " + f(g.cost_month);
  }
  function programTable(a) {
    var p = a.program || [];
    return '<table class="aprog"><thead><tr><th></th>' + [1, 2, 3, 4].map(function (n) { return "<th>Perioada " + n + "</th>"; }).join("") + "</tr></thead><tbody>" +
      p.map(function (day, d) {
        return "<tr><th>" + DAYS[d] + "</th>" + day.map(function (row, i) {
          return '<td><input type="time" value="' + esc(row[0]) + '" data-pt="' + d + ":" + i + '" aria-label="' + DAYS[d] + " perioada " + (i + 1) + ' ora">' +
            '<input type="number" step="0.5" min="' + a.min + '" max="' + a.max + '" value="' + row[1] + '" data-pv="' + d + ":" + i + '" aria-label="temperatură"> °C</td>';
        }).join("") + "</tr>";
      }).join("") + "</tbody></table>";
  }
  function card(a) {
    var id = esc(a.id), open = OPEN[a.id] || {};
    // Folded, a card shows its name, access and state on one line; a single apartment starts open.
    var unfolded = open.card != null ? open.card : DATA.apartments.length === 1;
    return '<details class="apt" data-apt="' + id + '" data-open="card"' + (unfolded ? " open" : "") + ">" +
      '<summary class="apt-sum"><div class="apt-head"><div><h3>' + esc(a.name) + "</h3>" +
        '<p class="apt-state">' + stateLine(a) + "</p></div>" +
        '<span class="apt-access acc-' + esc(a.access) + '">' + esc(ACCESS.filter(function (x) { return x[0] === a.access; })[0][1]) + "</span></div></summary>" +
      '<div class="muted small mono apt-ids">' + esc(a.climate) + (a.tuya_id ? " · " + esc(a.tuya_id) : " · fără ID Tuya") + "</div>" +
      '<div class="apt-ctl"><button type="button" class="small" data-temp="-1" aria-label="Mai rece">−</button><b>' + (a.hvac_mode === "off" ? "–" : num(a.target)) + ' °C</b>' +
        '<button type="button" class="small" data-temp="1" aria-label="Mai cald">+</button>' +
        '<span class="seg">' + ["program", "manual", "comfort", "away", "off"].map(function (m) {
          return '<button type="button" data-amode="' + m + '"' + (a.mode === m ? ' class="on"' : "") + ">" + MODE[m] + "</button>";
        }).join("") + "</span></div>" +
      '<div class="apt-grid">' +
        '<div class="apt-box"><h4>Acces locatari</h4>' +
          '<p class="small"><a href="' + esc(a.url) + '" target="_blank" rel="noopener">' + esc(a.url) + "</a></p>" +
          '<div class="btns"><button type="button" class="small" data-copy="' + esc(a.url) + '">Copiază linkul</button>' +
          '<a class="button small" href="print-ap?ids=' + id + '" target="_blank" rel="noopener">Printează QR</a>' +
          '<button type="button" class="small" data-code="new">Cod nou</button><button type="button" class="small" data-code="custom">Cod personalizat</button></div>' +
          '<div class="btns"><span class="seg">' + ACCESS.map(function (x) {
            return '<button type="button" data-access="' + x[0] + '"' + (a.access === x[0] ? ' class="on"' : "") + ">" + x[1] + "</button>";
          }).join("") + "</span></div>" +
          '<div class="btns"><span class="small">' + (a.pin_enabled ? "PIN activ" : "Fără PIN") + '</span><button type="button" class="small" data-apt-pin="set">' + (a.pin_enabled ? "Schimbă PIN-ul" : "Pune PIN") + "</button>" +
          (a.pin_enabled ? '<button type="button" class="small" data-apt-pin="remove">Scoate PIN-ul</button>' : "") +
          '<span class="muted small">' + a.open_pages + (a.open_pages === 1 ? " pagină deschisă" : " pagini deschise") + "</span></div></div>" +
        '<div class="apt-box"><h4>Protecție la îngheț</h4>' +
          '<p class="muted small">Nicio temperatură nu poate fi sub acest prag; e scris și pe termostat. Dacă apartamentul scade sub el, încălzirea pornește singură și primești o notificare.</p>' +
          '<div class="btns"><span class="unit"><input type="number" step="0.5" min="5" max="15" value="' + a.frost_temp + '" data-frost aria-label="Prag de îngheț"> °C</span>' +
          '<button type="button" class="small primary" data-save-frost>Salvează</button></div></div>' +
        '<div class="apt-box"><h4>Consum de gaz</h4>' +
          '<label class="small">Azi<select data-gas="gas_today">' + options(DATA.sensors, a.gas_today, "— niciun senzor —") + "</select></label>" +
          '<label class="small">Luna aceasta<select data-gas="gas_month">' + options(DATA.sensors, a.gas_month, "— niciun senzor —") + "</select></label>" +
          '<label class="small">Cost azi<select data-gas="cost_today">' + options(DATA.sensors, a.cost_today, "— niciun senzor —") + "</select></label>" +
          '<label class="small">Cost luna aceasta<select data-gas="cost_month">' + options(DATA.sensors, a.cost_month, "— niciun senzor —") + "</select></label>" +
          '<p class="muted small">Senzorii add-on-ului: sensor.facturare_&lt;unitate&gt;_gaz_azi / _gaz_luna (kWh) și _cost_azi / _cost_luna (RON).</p>' +
          '<label class="chk"><input type="checkbox" data-gas-on' + (a.gas_enabled ? " checked" : "") + "> Arată locatarilor</label>" +
          '<p class="muted small">' + gasLine(a) + "</p></div>" +
      "</div>" +
      '<details class="apt-more"' + (open.prog ? " open" : "") + ' data-open="prog"><summary>Program săptămânal' + (a.program_at ? ' <span class="muted small">· scris pe termostat ' + esc(new Date(a.program_at).toLocaleString("ro-RO")) + "</span>" : "") + "</summary>" +
        '<div class="scroll">' + programTable(a) + '</div><div class="btns"><button type="button" class="small primary" data-save-prog>Salvează pe termostat</button></div></details>' +
      '<details class="apt-more"' + (open.set ? " open" : "") + ' data-open="set"><summary>Setări</summary>' +
        '<div class="apt-set"><label class="small">Nume<input type="text" data-set="name" value="' + esc(a.name) + '"></label>' +
        '<label class="small">Termostat<select data-set="climate">' + options(DATA.climates, a.climate) + "</select></label>" +
        '<label class="small">ID Tuya (pentru program, blocare și îngheț)<input type="text" data-set="tuya_id" value="' + esc(a.tuya_id) + '"></label></div>' +
        '<div class="btns"><button type="button" class="small primary" data-save-set>Salvează</button><button type="button" class="small danger" data-delete>Șterge apartamentul</button></div></details>' +
      '<details class="apt-more"' + (open.hist ? " open" : "") + ' data-open="hist"><summary>Istoric temperatură</summary><div class="apt-hist" data-hist="' + id + '"></div></details>' +
      '<details class="apt-more"' + (open.log ? " open" : "") + ' data-open="log"><summary>Jurnal</summary><div data-log="' + id + '">' + logHtml(LOGS[a.id]) + "</div></details>" +
      "</details>";
  }
  var ACT = { set_temperature: "Temperatură", apartment_mode: "Mod", apartment_program: "Program săptămânal salvat", apartment_child_lock: "Blocare taste",
    apartment_presets: "Temperaturi preferate", apartment_settings: "Setări", apartment_added: "Apartament adăugat", frost_guard: "Protecție îngheț pornită",
    frost_guard_end: "Protecție îngheț oprită", pin_set: "PIN schimbat", pin_removed: "PIN scos", rotate_token: "Cod nou", code_custom: "Cod personalizat",
    pin_wrong: "PIN greșit", pin_locked: "PIN blocat (prea multe încercări)" };
  function logHtml(rows) {
    if (!rows) return '<p class="muted small">Se încarcă…</p>';
    if (!rows.length) return '<p class="muted small">Nicio modificare încă.</p>';
    return '<ol class="rlog">' + rows.map(function (r) {
      var who = r.client === "admin" ? "Admin" + (r.name ? " · " + r.name : "") : r.client === "controller" || r.client === "timer" ? "Automat" : "Locatar";
      var what = (ACT[r.action] || r.action) + (r.new != null && typeof r.new !== "object" ? ": " + (MODE[r.new] || r.new) : "");
      return '<li><time>' + new Date(r.ts * 1000).toLocaleString("ro-RO", { dateStyle: "short", timeStyle: "short" }) + '</time><span class="who">' + esc(who) + "</span><span>" + esc(what) + "</span></li>";
    }).join("") + "</ol>";
  }
  function render(force) {
    if (!DATA) return;
    var host = $("#apartments");
    // A field being edited (or edited and not saved yet) is not redrawn by the 10 s refresh.
    if (!force && (DIRTY || (host.contains(document.activeElement) && /INPUT|SELECT/.test(document.activeElement.tagName)))) return;
    DIRTY = false;
    host.innerHTML = DATA.apartments.length ? DATA.apartments.map(card).join("") :
      '<p class="empty">Niciun apartament încă. Adaugă-l pe primul cu <b>Adaugă apartament</b>: alege termostatul lui (Local Tuya). PIN-ul implicit e 1998.</p>';
    // The history charts live outside the redrawn HTML: put back (range and data kept), or drawn once opened.
    host.querySelectorAll("[data-hist]").forEach(function (ph) {
      var aid = ph.getAttribute("data-hist");
      if (HIST[aid]) ph.appendChild(HIST[aid]);
      else if ((OPEN[aid] || {}).hist) mountHist(aid, ph);
    });
    $("#apt-count").textContent = DATA.apartments.length + (DATA.apartments.length === 1 ? " apartament" : " apartamente");
  }

  var HIST = {};
  function mountHist(aid, ph) {
    if (!window.AptHistory) return;
    var box = document.createElement("div");
    HIST[aid] = box;
    ph.appendChild(box);
    window.AptHistory.mount(box, function (start, end) {
      return fetch("api/apartments/" + encodeURIComponent(aid) + "/history?start=" + encodeURIComponent(start) + "&end=" + encodeURIComponent(end), { cache: "no-store" })
        .then(function (r) { return r.json().then(function (b) { if (!r.ok) throw new Error(b.error || r.status); return b; }); });
    }, "ro");
  }
  function byId(id) { return DATA.apartments.filter(function (a) { return a.id === id; })[0]; }
  function refresh(row) {
    DATA.apartments = DATA.apartments.map(function (a) { return a.id === row.id ? row : a; });
    render(true);
  }
  function run(p, ok) { return p.then(function (row) { if (row && row.id) refresh(row); if (ok) flash(ok); }).catch(function (e) { flash(e.message); }); }

  $("#apartments").addEventListener("toggle", function (ev) {
    var d = ev.target, card0 = d.closest && d.closest("[data-apt]");
    if (!card0 || !d.getAttribute("data-open")) return;
    var id = card0.getAttribute("data-apt");
    OPEN[id] = OPEN[id] || {};
    OPEN[id][d.getAttribute("data-open")] = d.open;
    if (d.open && d.getAttribute("data-open") === "hist" && !HIST[id]) mountHist(id, d.querySelector("[data-hist]"));
  }, true);
  $("#apartments").addEventListener("click", function (ev) {
    var c = ev.target.closest("[data-apt]");
    if (!c) return;
    var id = c.getAttribute("data-apt"), a = byId(id), url = "api/apartments/" + encodeURIComponent(id), b;
    if ((b = ev.target.closest("[data-temp]"))) {
      var base0 = a.target != null && a.hvac_mode !== "off" ? a.target : a.comfort_temp;
      var v = Math.min(a.max, Math.max(a.min, base0 + 0.5 * +b.getAttribute("data-temp")));
      return run(post(url + "/action", { action: "temperature", temperature: v }));
    }
    if ((b = ev.target.closest("[data-amode]"))) {
      var m = b.getAttribute("data-amode");
      return run(post(url + "/action", { action: "mode", mode: m }), a.name + ": " + MODE[m]);
    }
    if ((b = ev.target.closest("[data-access]"))) {
      var acc = b.getAttribute("data-access");
      return run(post(url + "/settings", { access: acc }), a.name + ": acces " + ACCESS.filter(function (x) { return x[0] === acc; })[0][1].toLowerCase());
    }
    if ((b = ev.target.closest("[data-copy]"))) {
      var link = b.getAttribute("data-copy");
      return (navigator.clipboard ? navigator.clipboard.writeText(link) : Promise.reject()).then(function () { flash("Link copiat"); }, function () { flash(link); });
    }
    if ((b = ev.target.closest("[data-code]"))) {
      if (b.getAttribute("data-code") === "new") {
        return ask("Cod nou pentru " + a.name + "?", "Codul și QR-ul vechi nu mai funcționează. Trebuie printat și dat locatarilor codul nou.", "Cod nou")
          .then(function (yes) { if (yes) run(post(url + "/code", {}), "Cod nou generat"); });
      }
      return ask("Cod personalizat", "Între 4 și 64 de caractere: litere, cifre, - sau _. Codul vechi nu mai funcționează.", "Salvează", { value: "", placeholder: "ex. ap1-vox" })
        .then(function (code) { if (code) run(post(url + "/code", { code: code }), "Cod salvat"); });
    }
    if ((b = ev.target.closest("[data-apt-pin]"))) {
      if (b.getAttribute("data-apt-pin") === "remove") {
        return ask("Scoți PIN-ul?", "Oricine are linkul sau codul QR va putea folosi termostatul.", "Scoate PIN-ul")
          .then(function (yes) { if (yes) run(post(url + "/pin", { pin: null }), "PIN scos"); });
      }
      return ask("PIN nou pentru " + a.name, "Între 4 și 8 cifre. Telefoanele deschise trebuie să introducă PIN-ul nou.", "Salvează", { type: "password", numeric: true, maxLength: 8, placeholder: "PIN" })
        .then(function (pin) { if (pin) run(post(url + "/pin", { pin: pin }), "PIN schimbat"); });
    }
    if (ev.target.closest("[data-save-frost]")) {
      return run(post(url + "/settings", { frost_temp: c.querySelector("[data-frost]").value }), "Prag de îngheț salvat");
    }
    if (ev.target.closest("[data-save-prog]")) {
      var prog = a.program.map(function (day, d) {
        return day.map(function (row, i) {
          return [c.querySelector('[data-pt="' + d + ":" + i + '"]').value, parseFloat(c.querySelector('[data-pv="' + d + ":" + i + '"]').value)];
        });
      });
      return run(post(url + "/action", { action: "program", program: prog }), "Programul a fost scris pe termostat");
    }
    if (ev.target.closest("[data-save-set]")) {
      var body = {};
      c.querySelectorAll("[data-set]").forEach(function (el) { body[el.getAttribute("data-set")] = el.value; });
      return run(post(url + "/settings", body), "Setări salvate");
    }
    if (ev.target.closest("[data-delete]")) {
      return ask("Ștergi " + a.name + "?", "Codul, PIN-ul și setările lui se șterg. Termostatul rămâne în Home Assistant.", "Șterge")
        .then(function (yes) { if (yes) post(url + "/delete", {}).then(function () { flash("Apartament șters"); load(); }).catch(function (e) { flash(e.message); }); });
    }
  });
  $("#apartments").addEventListener("input", function (ev) {
    if (ev.target.matches("[data-pt],[data-pv],[data-set],[data-frost]")) DIRTY = true;
  });
  $("#apartments").addEventListener("change", function (ev) {
    var c = ev.target.closest("[data-apt]");
    if (!c) return;
    var url = "api/apartments/" + encodeURIComponent(c.getAttribute("data-apt"));
    if (ev.target.matches("[data-gas]")) {
      var body = {};
      body[ev.target.getAttribute("data-gas")] = ev.target.value;
      run(post(url + "/settings", body), "Senzor de gaz salvat");
    } else if (ev.target.matches("[data-gas-on]")) {
      run(post(url + "/settings", { gas_enabled: ev.target.checked }), ev.target.checked ? "Consumul se vede la locatari" : "Consumul e ascuns pentru locatari");
    }
  });

  $("#apt-add").addEventListener("click", function () {
    var f = $("#apt-form");
    f.hidden = !f.hidden;
    if (!f.hidden) {
      $("#apt-climate").innerHTML = options(DATA ? DATA.climates : [], "", "— alege termostatul —");
      $("#apt-name").focus();
    }
  });
  $("#apt-form").addEventListener("submit", function (ev) {
    ev.preventDefault();
    post("api/apartments", { name: $("#apt-name").value, climate: $("#apt-climate").value, tuya_id: $("#apt-tuya").value })
      .then(function (a) {
        $("#apt-form").hidden = true;
        $("#apt-form").reset();
        flash(a.name + " a fost adăugat. PIN: 1998" + (a.tuya_id ? "" : " · completează ID-ul Tuya în Setări"));
        load();
      }).catch(function (e) { flash(e.message); });
  });
  $("#apt-cancel").addEventListener("click", function () { $("#apt-form").hidden = true; });
  $("#apt-fold").addEventListener("click", function () {
    var cards = DATA ? DATA.apartments : [], anyClosed = document.querySelector("#apartments details.apt:not([open])");
    cards.forEach(function (a) { OPEN[a.id] = OPEN[a.id] || {}; OPEN[a.id].card = !!anyClosed; });
    render(true);
    this.textContent = anyClosed ? "Restrânge toate" : "Extinde toate";
  });

  window.addEventListener("hashchange", function () { if (visible()) load(); });
  if (visible()) load();
  setInterval(function () { if (visible() && !document.hidden) load(); }, 10000);
})();
