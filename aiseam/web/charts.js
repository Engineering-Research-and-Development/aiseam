/* Dependency-free SVG charts: lines (time), grouped bars (windows), state band. */
(function () {
  const NS = "http://www.w3.org/2000/svg";
  // petrol and orange first (the brand), then hues checked for colour-blind separation (dataviz validator)
  const PALETTE = ["#0b7ea3", "#e85d04", "#6a4ce2", "#f2a600", "#ee7fac", "#008a17", "#00b894", "#ec4647"];
  const STATE_COLORS = { RUNNING: "#1f8a3c", IDLE: "#d99400", FAULT: "#d0312d" };
  const TZ = "Europe/Rome";
  const nf = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 2 });
  const fmtNum = (v) => (v == null || Number.isNaN(v) ? "—" : nf.format(v));
  const fmtTime = (t, withDate) => new Date(t).toLocaleString("en-GB", withDate
    ? { timeZone: TZ, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }
    : { timeZone: TZ, hour: "2-digit", minute: "2-digit" });
  const fmtDay = (t) => new Date(t).toLocaleDateString("en-GB", { timeZone: TZ, day: "2-digit", month: "short" });

  function el(tag, attrs, parent) {
    const e = document.createElementNS(NS, tag);
    for (const k in attrs || {}) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }

  function niceTicks(min, max, count) {
    if (min === max) { min -= 1; max += 1; }
    const span = max - min;
    const step0 = span / Math.max(1, count);
    const mag = Math.pow(10, Math.floor(Math.log10(step0)));
    const norm = step0 / mag;
    const step = (norm >= 5 ? 10 : norm >= 2 ? 5 : norm >= 1 ? 2 : 1) * mag;
    const lo = Math.floor(min / step) * step;
    const hi = Math.ceil(max / step) * step;
    const ticks = [];
    for (let v = lo; v <= hi + step / 2; v += step) ticks.push(+v.toFixed(10));
    return { lo, hi, ticks };
  }

  const TIME_STEPS = [60e3, 5 * 60e3, 15 * 60e3, 30 * 60e3, 36e5, 3 * 36e5, 6 * 36e5, 12 * 36e5, 864e5, 2 * 864e5, 7 * 864e5];
  function timeTicks(t0, t1, count) {
    const step = TIME_STEPS.find((s) => (t1 - t0) / s <= count) || TIME_STEPS[TIME_STEPS.length - 1];
    const off = romeOffset(t0); // ticks aligned to Europe/Rome local time
    const first = Math.ceil((t0 + off) / step) * step - off;
    const out = [];
    for (let t = first; t <= t1; t += step) out.push(t);
    return { ticks: out, step };
  }
  function romeOffset(t) {
    const d = new Date(t);
    return new Date(d.toLocaleString("en-US", { timeZone: TZ })) - new Date(d.toLocaleString("en-US", { timeZone: "UTC" }));
  }

  function legend(container, items, kind) {
    if (items.length < 2) return;
    const lg = document.createElement("div");
    lg.className = "legend";
    items.forEach((it) => {
      const s = document.createElement("span");
      s.innerHTML = `<i class="swatch ${kind === "line" ? "line" : ""}" style="background:${it.color}"></i>`;
      s.appendChild(document.createTextNode(it.name));
      lg.appendChild(s);
    });
    container.appendChild(lg);
  }

  function frame(container, height) {
    container.innerHTML = "";
    container.classList.add("chart");
    const width = Math.max(320, container.clientWidth || 800);
    return { width, height };
  }

  function tooltip(container) {
    const tip = document.createElement("div");
    tip.className = "chart-tip";
    container.appendChild(tip);
    return {
      show(x, y, html) {
        tip.innerHTML = html;
        tip.style.display = "block";
        const w = tip.offsetWidth;
        const cw = container.clientWidth;
        tip.style.left = Math.min(cw - w - 4, Math.max(0, x + 14)) + "px";
        tip.style.top = Math.max(0, y - 10) + "px";
      },
      hide() { tip.style.display = "none"; },
    };
  }

  /* ---------------------------------------------------------------- lines */
  function line(container, opts) {
    const series = (opts.series || []).filter((s) => s.points && s.points.length);
    const height = opts.height || 260;
    const { width } = frame(container, height);
    if (!series.length) { container.innerHTML = '<div class="empty">No data in the interval</div>'; return; }
    series.forEach((s, i) => (s.color = s.color || PALETTE[i % PALETTE.length]));
    legend(container, series.map((s) => ({ name: s.name, color: s.color })), "line");
    const m = { l: 54, r: 14, t: opts.unit ? 24 : 10, b: 26 };
    const W = width - m.l - m.r, H = height - m.t - m.b;
    let t0 = Infinity, t1 = -Infinity, v0 = Infinity, v1 = -Infinity;
    series.forEach((s) => s.points.forEach(([t, v]) => {
      if (v == null) return;
      t0 = Math.min(t0, t); t1 = Math.max(t1, t); v0 = Math.min(v0, v); v1 = Math.max(v1, v);
    }));
    if (opts.zero && v0 > 0) v0 = 0;
    const y = niceTicks(v0, v1, 5);
    const X = (t) => m.l + (t1 === t0 ? W / 2 : ((t - t0) / (t1 - t0)) * W);
    const Y = (v) => m.t + H - ((v - y.lo) / (y.hi - y.lo)) * H;
    const svg = el("svg", { viewBox: `0 0 ${width} ${height}`, height, role: "img", "aria-label": opts.label || "line chart" }, container);
    const grid = el("g", { class: "grid" }, svg);
    const ax = el("g", { class: "axis" }, svg);
    y.ticks.forEach((v) => {
      el("line", { x1: m.l, x2: width - m.r, y1: Y(v), y2: Y(v) }, grid);
      const tx = el("text", { x: m.l - 8, y: Y(v) + 4, "text-anchor": "end" }, ax);
      tx.textContent = fmtNum(v);
    });
    if (opts.unit) { const u = el("text", { x: m.l - 8, y: 10, "text-anchor": "end" }, ax); u.textContent = opts.unit; }
    const tt = timeTicks(t0, t1, Math.max(3, Math.floor(W / 90)));
    tt.ticks.forEach((t) => {
      const tx = el("text", { x: X(t), y: height - 6, "text-anchor": "middle" }, ax);
      tx.textContent = tt.step >= 864e5 ? fmtDay(t) : fmtTime(t, false);
    });
    el("line", { class: "baseline", x1: m.l, x2: width - m.r, y1: m.t + H, y2: m.t + H }, svg);
    series.forEach((s) => {
      let d = "", pen = false;
      s.points.forEach(([t, v], i) => {
        if (v == null) { pen = false; return; }
        if (opts.step && pen) d += `H${X(t).toFixed(1)}V${Y(v).toFixed(1)}`;
        else d += `${pen ? "L" : "M"}${X(t).toFixed(1)},${Y(v).toFixed(1)}`;
        pen = true;
      });
      el("path", { d, fill: "none", stroke: s.color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }, svg);
      if (s.points.length === 1) el("circle", { cx: X(s.points[0][0]), cy: Y(s.points[0][1]), r: 4, fill: s.color }, svg);
    });
    // crosshair + tooltip
    const cross = el("line", { y1: m.t, y2: m.t + H, stroke: "#8fa2a8", "stroke-width": 1, "stroke-dasharray": "3 3", visibility: "hidden" }, svg);
    const dots = series.map((s) => el("circle", { r: 4, fill: s.color, stroke: "#fff", "stroke-width": 2, visibility: "hidden" }, svg));
    const hit = el("rect", { x: m.l, y: m.t, width: W, height: H, fill: "transparent" }, svg);
    const tip = tooltip(container);
    const nearest = (pts, t) => {
      let lo = 0, hi = pts.length - 1;
      while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (pts[mid][0] < t) lo = mid; else hi = mid; }
      return Math.abs(pts[lo][0] - t) <= Math.abs(pts[hi][0] - t) ? pts[lo] : pts[hi];
    };
    hit.addEventListener("mousemove", (ev) => {
      const rect = svg.getBoundingClientRect();
      const px = ((ev.clientX - rect.left) / rect.width) * width;
      const t = t0 + ((px - m.l) / W) * (t1 - t0);
      let html = "", tx = null;
      series.forEach((s, i) => {
        const p = nearest(s.points, t);
        if (tx === null) tx = p[0];
        dots[i].setAttribute("cx", X(p[0])); dots[i].setAttribute("cy", Y(p[1] ?? y.lo));
        dots[i].setAttribute("visibility", p[1] == null ? "hidden" : "visible");
        html += `<div class="r"><i class="swatch line" style="background:${s.color}"></i>${s.name}<b>${fmtNum(p[1])}${opts.unit ? " " + opts.unit : ""}</b></div>`;
      });
      cross.setAttribute("x1", X(tx)); cross.setAttribute("x2", X(tx)); cross.setAttribute("visibility", "visible");
      const lbl = opts.labels && opts.labels[tx] ? opts.labels[tx] : fmtTime(tx, true);
      tip.show((X(tx) / width) * rect.width, ((ev.clientY - rect.top)), `<div class="t">${lbl}</div>${html}`);
    });
    hit.addEventListener("mouseleave", () => { tip.hide(); cross.setAttribute("visibility", "hidden"); dots.forEach((d) => d.setAttribute("visibility", "hidden")); });
  }

  /* ---------------------------------------------------------------- grouped bars */
  function bars(container, opts) {
    const labels = opts.labels || [];
    const series = opts.series || [];
    const height = opts.height || 260;
    const { width } = frame(container, height);
    if (!labels.length || !series.length) { container.innerHTML = '<div class="empty">No data in the interval</div>'; return; }
    series.forEach((s, i) => (s.color = s.color || PALETTE[i % PALETTE.length]));
    legend(container, series.map((s) => ({ name: s.name, color: s.color })), "bar");
    const m = { l: 54, r: 10, t: opts.unit ? 24 : 10, b: 30 };
    const W = width - m.l - m.r, H = height - m.t - m.b;
    let v0 = 0, v1 = 0;
    series.forEach((s) => s.values.forEach((v) => { if (v != null) { v0 = Math.min(v0, v); v1 = Math.max(v1, v); } }));
    const y = niceTicks(v0, v1, 5);
    const Y = (v) => m.t + H - ((v - y.lo) / (y.hi - y.lo)) * H;
    const svg = el("svg", { viewBox: `0 0 ${width} ${height}`, height, role: "img", "aria-label": opts.label || "bar chart" }, container);
    const grid = el("g", { class: "grid" }, svg);
    const ax = el("g", { class: "axis" }, svg);
    y.ticks.forEach((v) => {
      el("line", { x1: m.l, x2: width - m.r, y1: Y(v), y2: Y(v) }, grid);
      const tx = el("text", { x: m.l - 8, y: Y(v) + 4, "text-anchor": "end" }, ax); tx.textContent = fmtNum(v);
    });
    if (opts.unit) { const u = el("text", { x: m.l - 8, y: 10, "text-anchor": "end" }, ax); u.textContent = opts.unit; }
    const band = W / labels.length;
    const inner = Math.min(band * 0.78, series.length * 28);
    const bw = Math.max(2, inner / series.length - 2);
    const every = Math.ceil(labels.length / Math.max(1, Math.floor(W / 110)));
    const tip = tooltip(container);
    labels.forEach((lab, i) => {
      const cx = m.l + band * i + band / 2;
      if (i % every === 0) { const tx = el("text", { x: cx, y: height - 8, "text-anchor": "middle" }, ax); tx.textContent = opts.short ? opts.short(lab) : lab; }
      series.forEach((s, j) => {
        const v = s.values[i];
        if (v == null) return;
        const x = cx - inner / 2 + j * (bw + 2) + 1;
        const yv = Y(v), y0 = Y(0), h = Math.abs(y0 - yv);
        const top = Math.min(yv, y0), r = Math.min(4, bw / 2, h);
        const d = v >= 0
          ? `M${x},${y0}V${top + r}Q${x},${top} ${x + r},${top}H${x + bw - r}Q${x + bw},${top} ${x + bw},${top + r}V${y0}Z`
          : `M${x},${y0}V${top + h - r}Q${x},${top + h} ${x + r},${top + h}H${x + bw - r}Q${x + bw},${top + h} ${x + bw},${top + h - r}V${y0}Z`;
        el("path", { d, fill: s.color }, svg);
      });
      const hit = el("rect", { x: m.l + band * i, y: m.t, width: band, height: H, fill: "transparent" }, svg);
      hit.addEventListener("mousemove", (ev) => {
        const rect = svg.getBoundingClientRect();
        const rows = series.map((s) => `<div class="r"><i class="swatch" style="background:${s.color}"></i>${s.name}<b>${fmtNum(s.values[i])}${opts.unit ? " " + opts.unit : ""}</b></div>`).join("");
        hit.setAttribute("fill", "rgba(19,111,138,.05)");
        tip.show(ev.clientX - rect.left, ev.clientY - rect.top, `<div class="t">${lab}</div>${rows}`);
      });
      hit.addEventListener("mouseleave", () => { hit.setAttribute("fill", "transparent"); tip.hide(); });
    });
    el("line", { class: "baseline", x1: m.l, x2: width - m.r, y1: Y(0), y2: Y(0) }, svg);
  }

  /* ---------------------------------------------------------------- state band */
  function band(container, opts) {
    const segs = opts.segments || [];
    const height = opts.height || 64;
    const { width } = frame(container, height);
    if (!segs.length) { container.innerHTML = '<div class="empty">No state in the interval</div>'; return; }
    const states = [...new Set(segs.map((s) => s[2]))].sort();
    const colors = {};
    states.forEach((s, i) => (colors[s] = STATE_COLORS[s] || PALETTE[i % PALETTE.length]));
    const lg = document.createElement("div"); lg.className = "legend";
    states.forEach((s) => { const sp = document.createElement("span"); sp.innerHTML = `<i class="swatch" style="background:${colors[s]}"></i>${s}`; lg.appendChild(sp); });
    container.appendChild(lg);
    const m = { l: 10, r: 10, t: 4, b: 22 };
    const W = width - m.l - m.r;
    const t0 = segs[0][0], t1 = segs[segs.length - 1][1] || segs[segs.length - 1][0] + 1;
    const X = (t) => m.l + ((t - t0) / Math.max(1, t1 - t0)) * W;
    const svg = el("svg", { viewBox: `0 0 ${width} ${height}`, height, role: "img", "aria-label": "state over time" }, container);
    const tip = tooltip(container);
    segs.forEach(([a, b, s]) => {
      const x = X(a), w = Math.max(1, X(b) - X(a) - 1);
      const r = el("rect", { x, y: m.t, width: w, height: height - m.t - m.b, fill: colors[s] }, svg);
      r.addEventListener("mousemove", (ev) => {
        const rect = svg.getBoundingClientRect();
        const mins = Math.round((b - a) / 60e3);
        tip.show(ev.clientX - rect.left, ev.clientY - rect.top, `<div class="t">${s}</div><div class="r">${fmtTime(a, true)} → ${fmtTime(b, false)}<b>${mins} min</b></div>`);
      });
      r.addEventListener("mouseleave", () => tip.hide());
    });
    const ax = el("g", { class: "axis" }, svg);
    const tt = timeTicks(t0, t1, Math.max(3, Math.floor(W / 90)));
    tt.ticks.forEach((t) => { const tx = el("text", { x: X(t), y: height - 6, "text-anchor": "middle" }, ax); tx.textContent = tt.step >= 864e5 ? fmtDay(t) : fmtTime(t, false); });
  }

  window.Charts = { line, bars, band, PALETTE, fmtNum, fmtTime, fmtDay };
})();
