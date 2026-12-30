(function () {
  "use strict";
  // Temperature history of an apartment thermostat: room temperature (blue), target (yellow, steps) and the
  // periods it heated (orange, under the room temperature), from HA's recorder. Ranges 24 h / 7 days / 30 days /
  // everything the recorder keeps, or two dates picked by hand. Used by the residents' page and the admin page.
  //   AptHistory.mount(el, function (startIso, endIso) { return Promise<data> }, "ro" | "en")
  var NS = "http://www.w3.org/2000/svg";
  var TXT = {
    ro: { h24: "24 h", d7: "7 zile", d30: "30 de zile", all: "Tot", from: "De la", to: "Până la", show: "Arată",
      cur: "În cameră", target: "Țintă", heating: "Încălzește", idle: "Nu încălzește", off: "Oprit",
      loading: "Se încarcă istoricul…", empty: "Nicio înregistrare în perioada aleasă.", error: "Istoricul nu se poate încărca",
      heated: "a încălzit {h} din {t}", since: "Date din {d}", badRange: "Alege o dată de început înaintea celei de sfârșit." },
    en: { h24: "24 h", d7: "7 days", d30: "30 days", all: "All", from: "From", to: "To", show: "Show",
      cur: "Room", target: "Target", heating: "Heating", idle: "Not heating", off: "Off",
      loading: "Loading history…", empty: "No records in this period.", error: "Cannot load the history",
      heated: "heated {h} of {t}", since: "Data since {d}", badRange: "Pick a start date before the end date." }
  };
  var RANGES = [["h24", 1], ["d7", 7], ["d30", 30], ["all", 400]];
  var DAY = 86400000;

  function el(tag, attrs, parent) {
    var e = document.createElementNS(NS, tag);
    for (var k in attrs) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }
  function fmt(v, lang) { return v == null ? "–" : (lang === "ro" ? Number(v).toFixed(1).replace(".", ",") : Number(v).toFixed(1)); }
  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function dateInput(ms) { var d = new Date(ms); return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()); }
  function dur(ms, lang) {
    var m = Math.round(ms / 60000), h = Math.floor(m / 60);
    if (h >= 48) return Math.round(h / 24) + (lang === "ro" ? " zile" : " days");
    return h ? h + " h" + (m % 60 ? " " + (m % 60) + " min" : "") : m + " min";
  }
  // Value of a step series at time t (last point at or before t).
  function at(series, t) {
    var lo = 0, hi = series.length - 1, best = -1;
    while (lo <= hi) { var mid = (lo + hi) >> 1; if (series[mid][0] <= t) { best = mid; lo = mid + 1; } else hi = mid - 1; }
    return best < 0 ? null : series[best][1];
  }

  function mount(host, load, lang) {
    // Styles: history.css (an inline <style> is blocked by the pages' Content-Security-Policy).
    lang = TXT[lang] ? lang : "ro";
    var T = TXT[lang], loc = lang === "ro" ? "ro-RO" : "en-GB";
    host.classList.add("ahist");
    host.innerHTML =
      '<div class="ahist-bar"><div class="ahist-ranges" role="group">' +
      RANGES.map(function (r) { return '<button type="button" data-range="' + r[0] + '">' + T[r[0]] + "</button>"; }).join("") +
      '</div><form class="ahist-custom"><label>' + T.from + ' <input type="date" name="from"></label><label>' + T.to +
      ' <input type="date" name="to"></label><button type="submit">' + T.show + "</button></form></div>" +
      '<div class="ahist-legend"><span class="k-cur">' + T.cur + '</span><span class="k-target">' + T.target + '</span><span class="k-heat">' + T.heating +
      '</span><span class="ahist-sum"></span></div>' +
      '<div class="ahist-plot"><p class="ahist-msg"></p><div class="ahist-tip" hidden></div></div>';
    var plot = host.querySelector(".ahist-plot"), msg = host.querySelector(".ahist-msg"), tip = host.querySelector(".ahist-tip");
    var form = host.querySelector(".ahist-custom"), sum = host.querySelector(".ahist-sum");
    var data = null, svg = null, range = "h24", seq = 0;

    function setRange(key, start, end) {
      range = key;
      host.querySelectorAll("[data-range]").forEach(function (b) { b.classList.toggle("on", b.getAttribute("data-range") === key); });
      var my = ++seq;
      msg.textContent = T.loading; msg.hidden = false;
      load(new Date(start).toISOString(), new Date(end).toISOString()).then(function (d) {
        if (my !== seq) return;
        data = d;
        form.from.value = dateInput(key === "all" && d.first ? Math.max(d.first, d.start) : d.start);
        form.to.value = dateInput(d.end);
        draw();
      }).catch(function (e) {
        if (my !== seq) return;
        data = null; if (svg) { svg.remove(); svg = null; }
        msg.textContent = T.error + (e && e.message ? ": " + e.message : ""); msg.hidden = false; sum.textContent = "";
      });
    }
    host.querySelector(".ahist-ranges").addEventListener("click", function (ev) {
      var b = ev.target.closest("[data-range]");
      if (!b) return;
      var days = RANGES.filter(function (r) { return r[0] === b.getAttribute("data-range"); })[0][1], now = Date.now();
      setRange(b.getAttribute("data-range"), now - days * DAY, now);
    });
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      if (!form.from.value || !form.to.value) return;
      var s = new Date(form.from.value + "T00:00").getTime(), e = new Date(form.to.value + "T00:00").getTime() + DAY;
      if (s >= e) { msg.textContent = T.badRange; msg.hidden = false; return; }
      setRange("custom", s, Math.min(e, Date.now()));
    });

    function draw() {
      if (svg) { svg.remove(); svg = null; }
      tip.hidden = true;
      if (!data) return;
      var cur = data.cur || [], tg = data.target || [], heat = data.heating || [];
      // The view starts at the first record (for "Tot", the recorder's oldest).
      var x0 = Math.max(data.start, range === "all" && data.first ? data.first : data.start), x1 = data.end;
      var heated = heat.reduce(function (s, h) { return s + Math.max(0, Math.min(h[1], x1) - Math.max(h[0], x0)); }, 0);
      sum.textContent = (cur.length ? T.heated.replace("{h}", dur(heated, lang)).replace("{t}", dur(x1 - x0, lang)) : "") +
        (range === "all" && data.first ? " · " + T.since.replace("{d}", new Date(data.first).toLocaleDateString(loc)) : "");
      if (!cur.length && !tg.some(function (p) { return p[1] != null; })) { msg.textContent = T.empty; msg.hidden = false; return; }
      msg.hidden = true;
      var W = Math.max(280, plot.clientWidth), H = W < 520 ? 220 : 280, L = 34, R = 10, Tp = 18, B = 26;
      var vals = cur.map(function (p) { return p[1]; }).concat(tg.filter(function (p) { return p[1] != null; }).map(function (p) { return p[1]; }));
      var lo = Math.floor(Math.min.apply(null, vals) - 0.3), hi = Math.ceil(Math.max.apply(null, vals) + 0.3);
      if (hi - lo < 2) { hi = lo + 2; }
      var stepY = hi - lo > 12 ? 4 : hi - lo > 6 ? 2 : 1;
      lo = Math.floor(lo / stepY) * stepY; hi = Math.ceil(hi / stepY) * stepY;
      function X(t) { return L + (t - x0) / (x1 - x0) * (W - L - R); }
      function Y(v) { return Tp + (hi - v) / (hi - lo) * (H - Tp - B); }
      svg = el("svg", { viewBox: "0 0 " + W + " " + H, width: W, height: H, role: "img" });
      plot.insertBefore(svg, plot.firstChild);
      // Grid and axes
      el("text", { x: 4, y: 11, "class": "ah-unit" }, svg).textContent = "°C";
      for (var v = lo; v <= hi + 1e-9; v += stepY) {
        el("line", { x1: L, x2: W - R, y1: Y(v), y2: Y(v), "class": "ah-grid" }, svg);
        el("text", { x: L - 6, y: Y(v) + 4, "class": "ah-y" }, svg).textContent = v;
      }
      var span = x1 - x0, ticks = [], d = new Date(x0), stepH;
      if (span <= 2 * DAY) {
        stepH = span <= DAY * 1.1 ? 4 : 6;
        d.setMinutes(0, 0, 0); d.setHours(Math.ceil(d.getHours() / stepH) * stepH);
        for (; d.getTime() <= x1; d.setHours(d.getHours() + stepH)) ticks.push([d.getTime(), d.getHours() === 0
          ? d.toLocaleDateString(loc, { day: "numeric", month: "short" }) : pad(d.getHours()) + ":00", d.getHours() === 0]);
      } else {
        var every = span <= 10 * DAY ? 1 : span <= 45 * DAY ? 5 : span <= 120 * DAY ? 14 : 30;
        d.setHours(0, 0, 0, 0); d.setDate(d.getDate() + 1);
        for (var i = 0; d.getTime() <= x1; d.setDate(d.getDate() + 1), i++) {
          if (every === 1 || (every < 30 ? d.getDate() % every === 1 : d.getDate() === 1))
            ticks.push([d.getTime(), d.toLocaleDateString(loc, every === 1 ? { weekday: "short", day: "numeric" } : { day: "numeric", month: "short" }), d.getDate() === 1]);
        }
      }
      ticks.forEach(function (tk) {
        if (X(tk[0]) < L + 16 || X(tk[0]) > W - R - 16) return;  // a label cut by the edge
        el("line", { x1: X(tk[0]), x2: X(tk[0]), y1: Tp, y2: H - B, "class": "ah-grid" }, svg);
        var lab = el("text", { x: X(tk[0]), y: H - 8, "class": "ah-x" + (tk[2] ? " strong" : "") }, svg);
        lab.textContent = tk[1];
      });
      // Heating: filled under the room temperature (to the bottom when there is no reading).
      var base = Y(lo);
      heat.forEach(function (h) {
        var a = Math.max(h[0], x0), b = Math.min(h[1], x1);
        if (b <= a) return;
        var pts = [[a, at(cur, a)]].concat(cur.filter(function (p) { return p[0] > a && p[0] < b; }));
        var path = "M" + X(a) + "," + base;
        pts.forEach(function (p, i) {
          var y = p[1] == null ? Tp : Y(p[1]);
          path += i === 0 ? "L" + X(a) + "," + y : "H" + X(p[0]) + "V" + y;
        });
        path += "H" + X(b) + "V" + base + "Z";
        el("path", { d: path, "class": "ah-heat" }, svg);
      });
      // Target (steps, broken while off) and room temperature (steps).
      function stepPath(series) {
        var p = "", open = false;
        series.forEach(function (pt) {
          var t = Math.max(pt[0], x0);
          if (pt[1] == null) { if (open) p += "H" + X(t); open = false; return; }
          var y = Y(pt[1]);
          if (!open) { p += "M" + X(t) + "," + y; open = true; } else p += "H" + X(t) + "V" + y;
        });
        if (open) p += "H" + X(x1);
        return p;
      }
      if (tg.length) el("path", { d: stepPath(tg), "class": "ah-target" }, svg);
      if (cur.length) el("path", { d: stepPath(cur), "class": "ah-cur" }, svg);
      // Hover / touch: a line, two dots and the values at that moment.
      var cursor = el("line", { y1: Tp, y2: H - B, "class": "ah-cursor", visibility: "hidden" }, svg);
      var dotC = el("circle", { r: 4, "class": "ah-dot-cur", visibility: "hidden" }, svg);
      var dotT = el("circle", { r: 4, "class": "ah-dot-target", visibility: "hidden" }, svg);
      function move(ev) {
        var r = svg.getBoundingClientRect(), px = (ev.touches ? ev.touches[0].clientX : ev.clientX) - r.left;
        if (px < L || px > W - R) return hide();
        var t = x0 + (px - L) / (W - L - R) * (x1 - x0), c = at(cur, t), g = at(tg, t);
        var on = heat.some(function (h) { return h[0] <= t && t < h[1]; });
        cursor.setAttribute("x1", px); cursor.setAttribute("x2", px); cursor.setAttribute("visibility", "visible");
        [[dotC, c], [dotT, g]].forEach(function (p) {
          if (p[1] == null) return p[0].setAttribute("visibility", "hidden");
          p[0].setAttribute("cx", px); p[0].setAttribute("cy", Y(p[1])); p[0].setAttribute("visibility", "visible");
        });
        tip.innerHTML = "<b>" + new Date(t).toLocaleString(loc, { day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit" }) + "</b>" +
          '<span class="k-cur">' + T.cur + ": " + fmt(c, lang) + " °C</span>" +
          '<span class="k-target">' + T.target + ": " + (g == null ? T.off : fmt(g, lang) + " °C") + "</span>" +
          '<span class="' + (on ? "k-heat" : "k-idle") + '">' + (on ? T.heating : T.idle) + "</span>";
        tip.hidden = false;
        var left = px + 14, tw = tip.offsetWidth;
        if (left + tw > W) left = Math.max(0, px - tw - 14);
        tip.style.left = left + "px";
      }
      function hide() {
        tip.hidden = true;
        [cursor, dotC, dotT].forEach(function (e) { e.setAttribute("visibility", "hidden"); });
      }
      svg.addEventListener("pointermove", move);
      svg.addEventListener("pointerdown", move);
      svg.addEventListener("pointerleave", hide);
    }
    var lastW = 0;
    if (window.ResizeObserver) new ResizeObserver(function () {
      var w = plot.clientWidth;
      if (w && Math.abs(w - lastW) > 4) { lastW = w; draw(); }
    }).observe(plot);
    var now = Date.now();
    setRange("h24", now - DAY, now);
    return { reload: function () { host.querySelector('[data-range="' + (range === "custom" ? "h24" : range) + '"]').click(); } };
  }
  window.AptHistory = { mount: mount };
})();
