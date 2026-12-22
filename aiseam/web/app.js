/* AISEAM — GUI (single-page app without a build step: plain JS, hash routing). */
const API = "/api/v1";
const TZ = "Europe/Rome";
const app = document.getElementById("app");
const S = { status: null, timers: [], functions: null, levels: [] };

/* ------------------------------------------------------------------ utilities */
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const nf = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 2 });
const num = (v) => (v == null ? "—" : nf.format(v));
const dt = (t) => (t ? new Date(t).toLocaleString("en-GB", { timeZone: TZ, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—");
const hm = (t) => new Date(t).toLocaleTimeString("en-GB", { timeZone: TZ, hour: "2-digit", minute: "2-digit", second: "2-digit" });
function ago(t) {
  if (!t) return "never";
  const s = Math.round((Date.now() - t) / 1000);
  if (s < 60) return `${s} s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  return `${Math.round(s / 3600)} h ago`;
}
const short = (p) => (p || "").split("/").slice(-1)[0];
/* group labels: the shortest suffix that tells them apart (cell-1 exists in two lines) */
function groupLabeler(groups) {
  const parts = groups.map((g) => (g === "*" ? ["total"] : g.split("/")));
  for (let n = 1; n <= 8; n++) {
    const labs = parts.map((p) => p.slice(-n).join("/"));
    if (new Set(labs).size === labs.length) { const m = new Map(groups.map((g, i) => [g, labs[i]])); return (g) => m.get(g); }
  }
  return (g) => g;
}
const tail = (p, n = 3) => (p || "").split("/").slice(-n).join("/");
const ICON = {
  search: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2"><circle cx="9" cy="9" r="6"/><path d="m14 14 4 4"/></svg>',
  copy: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="7" y="7" width="10" height="10" rx="2"/><path d="M13 7V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2h2"/></svg>',
  edit: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 16h3l9-9-3-3-9 9z"/></svg>',
  trash: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M4 6h12M8 6V4h4v2M6 6l1 10h6l1-10"/></svg>',
  refresh: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M16 10a6 6 0 1 1-2-4.5M16 3v4h-4"/></svg>',
  close: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2"><path d="m5 5 10 10M15 5 5 15"/></svg>',
  plus: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2"><path d="M10 4v12M4 10h12"/></svg>',
  plug: '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M7 3v4M13 3v4M5 7h10v3a5 5 0 0 1-10 0zM10 15v3"/></svg>',
};

async function api(path, opts = {}) {
  const init = { method: opts.method || "GET", headers: {} };
  if (opts.body !== undefined) { init.body = JSON.stringify(opts.body); init.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path.startsWith("/") ? path : `${API}/${path}`, init);
  const text = await r.text();
  let data;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!r.ok) {
    let msg = data && data.detail ? data.detail : `HTTP ${r.status}`;
    if (Array.isArray(msg)) msg = msg.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ");
    const err = new Error(msg); err.status = r.status; throw err;
  }
  return data;
}
function toast(msg, err) {
  const t = document.createElement("div");
  t.className = "toast" + (err ? " err" : "");
  t.textContent = msg;
  document.getElementById("toasts").appendChild(t);
  setTimeout(() => t.remove(), err ? 6000 : 3500);
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast("Copied to the clipboard"); }
  catch { toast("Copy failed", true); }
}
const NULL_EL = { set innerHTML(_v) {}, set textContent(_v) {}, set onclick(_v) {}, set oninput(_v) {}, set onchange(_v) {}, set onsubmit(_v) {}, style: {}, classList: { add() {}, remove() {}, toggle() {} } };
function el(id) { return document.getElementById(id) || NULL_EL; }
function setText(id, v) { const e = document.getElementById(id); if (e) e.textContent = v; }
function every(ms, fn) { fn(); S.timers.push(setInterval(fn, ms)); }
function statusBadge(s) {
  const map = { active: ["good", "active"], backfilling: ["primary", "computing history"], pending: ["warn", "pending"],
    error: ["crit", "error"], paused: ["", "paused"], working: ["primary", "running"], completed: ["good", "completed"], failed: ["crit", "failed"] };
  const [cls, label] = map[s] || ["", s];
  return `<span class="badge ${cls}">${esc(label)}</span>`;
}
const ownerBadge = (o) => `<span class="badge ${o === "agent" ? "violet" : ""}">${o === "agent" ? "agent" : o === "seed" ? "example" : "user"}</span>`;
/* alarm priorities: colour and letter */
const SEV = ["critical", "high", "medium", "low"];
const SEV_LABEL = { critical: "Critical", high: "High", medium: "Medium", low: "Low" };
const sevChip = (s) => `<span class="sev sev-${esc(s)}" title="${esc(SEV_LABEL[s] || s)} priority">${esc((s || "?")[0].toUpperCase())}</span>`;
function windowText(w) {
  if (!w) return "—";
  if (w.type === "fixed") return `fixed ${w.size}`;
  if (w.type === "rolling") return `rolling ${w.size} every ${w.step || "1m"}`;
  if (w.type === "calendar") return { day: "day", week: "week", month: "month" }[w.unit] || w.unit;
  if (w.type === "shift") return "shifts";
  return w.type;
}
function copyLine(text, href) {
  return `<div class="copy-line"><span title="${esc(text)}">${href ? `<a href="${esc(href)}" target="_blank" rel="noopener">${esc(text)}</a>` : esc(text)}</span>
    <button class="icon-btn" data-copy="${esc(text)}" title="Copy">${ICON.copy}</button></div>`;
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-copy]");
  if (b) { e.preventDefault(); copy(b.dataset.copy); }
});

/* ------------------------------------------------------------------ global status */
const STATE_LABEL = { ok: "Answering", stale: "Stale", empty: "No values", error: "Error", unbound: "Not bound" };
const lamp = (state, cls = "") => `<span class="lamp ${state ? "st-" + esc(state) : ""} ${cls}" title="${esc(STATE_LABEL[state] || state || "")}"></span>`;
function worstState(sum) {
  if (!sum || !sum.leaves) return "";
  return sum.error || sum.unbound ? "error" : sum.stale || sum.empty ? "stale" : "ok";
}
async function refreshStatus() {
  const set = (id, html) => { const e = document.getElementById(id); if (e) e.innerHTML = html; };
  try {
    S.status = await api("status");
    S.levels = S.status.levels || [];
    const st = S.status;
    document.querySelector("#health .dot").className = "dot " + (st.last_error ? "err" : st.ready ? "ok" : "warn");
    setText("health-text", st.last_error ? "Loop error" : st.ready ? "Running" : "Starting: initial ingestion");
    set("sb-context", `Context <b>v${st.catalog_version}</b>`);
    set("sb-series", `Series <b>${st.series}</b>`);
    const hs = (st.health || {}).summary;
    set("sb-binding", hs && hs.leaves ? `${lamp(worstState(hs))}<span>Binding <b>${hs.aligned}/${hs.leaves}</b> answering</span>` : `${lamp("")}<span>Binding not checked yet</span>`);
    set("sb-ingest", `Ingested <b>${ago(st.ingest.at)}</b>`);
    const al = st.alarms || { by_severity: {} };
    const worst = SEV.find((k) => (al.by_severity || {})[k]);
    set("sb-alarms", al.total ? `${sevChip(worst)}<span>Alarms <b>${al.total}</b>${al.unacked ? `, ${al.unacked} not acknowledged` : ""}</span>` : "<span>No alarms</span>");
    const nc = document.getElementById("nav-alarms");
    if (nc) { nc.hidden = !al.unacked; nc.textContent = al.unacked || ""; nc.className = `nav-count ${worst || ""}`; nc.title = `${al.unacked} not acknowledged`; }
    set("sb-time", new Date().toLocaleTimeString("en-GB", { timeZone: TZ }));
    showPlant(st.plant);
  } catch {
    document.querySelector("#health .dot").className = "dot err";
    setText("health-text", "AISEAM not reachable");
  }
}
setInterval(refreshStatus, 5000);

/* the plant being monitored: topbar label, browser tab, Overview heading */
function showPlant(plant) {
  const name = (plant && plant.name) || "";
  S.plant = name;
  const lab = document.getElementById("plant-label");
  if (lab) { lab.textContent = name; lab.hidden = !name; lab.title = name; }
  document.title = name ? `${name} · AISEAM` : "AISEAM";
  const h = document.getElementById("plant-name");
  if (h && !h.dataset.editing) {
    h.textContent = name || "Overview";
    const b = document.getElementById("plant-edit");
    if (b) b.innerHTML = name ? `${ICON.edit} Rename` : `${ICON.edit} Name this plant`;
  }
}

/* ------------------------------------------------------------------ router */
const routes = { "": pageHome, adapters: pageAdapters, context: pageContext, binding: pageBinding, aggregations: pageAggregations, alarms: pageAlarms, api: pageAPI, mcp: pageMCP, jobs: pageJobs };
async function route() {
  S.timers.forEach(clearInterval); S.timers = [];
  el("modal-root").innerHTML = "";
  app.onclick = null;
  const raw = location.hash.replace(/^#\/?/, "");
  const [pathPart, query] = raw.split("?");
  const parts = pathPart.split("/").filter(Boolean).map(decodeURIComponent);
  const params = Object.fromEntries(new URLSearchParams(query || ""));
  const page = parts[0] || "";
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("active", (a.dataset.page === "home" ? "" : a.dataset.page) === page));
  if (!S.status) await refreshStatus();
  const fn = routes[page] || pageHome;
  app.innerHTML = "";
  try { await fn(parts.slice(1), params); }
  catch (e) { app.innerHTML = `<div class="card card-body"><div class="msg err"><span class="ico">!</span>${esc(e.message)}</div></div>`; }
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", route);
route();

/* ================================================================== OVERVIEW */
async function pageHome() {
  app.innerHTML = `
  <div class="page-head">
    <div><div class="plant-head" id="plant-head"><h1 id="plant-name">${esc(S.plant || "Overview")}</h1>
        <button class="btn btn-sm btn-ghost" id="plant-edit">${ICON.edit} ${S.plant ? "Rename" : "Name this plant"}</button></div>
      <div class="sub">Context from pluggable context providers, values from pluggable time-series sources. AISEAM binds them, computes the aggregates and watches the alarm rules. It serves both through the REST API and the MCP server, and publishes the alarms on MQTT.</div></div>
    <div class="actions">
      <a class="btn" href="#/adapters">Adapters</a>
      <a class="btn btn-primary" href="#/aggregations?new=1">${ICON.plus} New aggregation</a>
    </div>
  </div>
  <div class="grid cols-6" id="tiles" style="gap:4px"></div>
  <div class="grid cols-2" style="margin-top:8px">
    <div class="card"><div class="card-head"><h2>How it is wired now</h2><a class="small" href="#/adapters">Change</a></div><div class="card-body" id="arch"></div></div>
    <div class="card"><div class="card-head"><h2>Activity</h2><span class="faint small">updates by itself</span></div><ul class="feed" id="feed" style="max-height:340px;overflow:auto"></ul></div>
  </div>
  <div class="card" style="margin-top:8px"><div class="card-head"><h2>Recent jobs</h2><a href="#/jobs" class="small">All jobs</a></div><div class="table-wrap" id="jobs"></div></div>`;
  el("plant-edit").onclick = editPlantName;
  every(4000, async () => {
    await refreshStatus();
    const st = S.status;
    if (!st) return;
    const b = st.binding || {};
    const tiles = [
      ["Context", `v${st.catalog_version}`, `${st.nodes} nodes · ${st.adapters.context.filter((a) => a.enabled).length} provider(s)`],
      ["Binding health", (st.health && st.health.summary.leaves) ? `${st.health.summary.aligned}/${st.health.summary.leaves}` : `${b.bound || 0}/${b.leaves || 0}`,
        (st.health && st.health.summary.leaves) ? `leaves answering, ${st.health.summary.error} errors, ${st.health.summary.unbound} not bound` : "not checked yet", "#/binding",
        st.health ? worstState(st.health.summary) : ""],
      ["Alarms in force", (st.alarms || {}).total || 0, (st.alarms || {}).total ? `${st.alarms.unacked} not acknowledged · ${st.alarms.rules} rules` : `${(st.alarms || {}).rules || 0} rules watching`, "#/alarms"],
      ["Aggregations", st.aggregations, `${num(st.results)} stored results`],
      ["Generated routes", st.generated_routes.data + st.generated_routes.agg, `${st.generated_routes.data} data · ${st.generated_routes.agg} aggregations`],
      ["MCP tools", st.mcp_tools.static + st.mcp_tools.generated, `${st.mcp_tools.static} static · ${st.mcp_tools.generated} generated`],
    ];
    el("tiles").innerHTML = tiles.map(([l, v, h, href, st2]) =>
      `<${href ? `a href="${href}"` : "div"} class="tile"><div class="label">${l}</div><div class="value">${st2 !== undefined ? lamp(st2) : ""}${esc(v)}</div><div class="hint">${esc(h)}</div></${href ? "a" : "div"}>`).join("");
    let aggs = S.aggs || [], rules = S.alarmRules || [];
    try { [aggs, rules] = await Promise.all([api("aggregations"), api("alarms/rules")]); S.aggs = aggs; S.alarmRules = rules; } catch { /* keep the last lists */ }
    const archBox = document.getElementById("arch");
    if (archBox) archBox.innerHTML = archSVG(st, aggs, rules, archBox.clientWidth < 560);
    const ev = await api("events?limit=40");
    el("feed").innerHTML = ev.map(feedItem).join("") || '<div class="empty">No events</div>';
    renderJobs(document.getElementById("jobs"), (await api("jobs?limit=6")));
  });
}
function editPlantName() {
  const head = document.getElementById("plant-head"), h = document.getElementById("plant-name");
  if (!head || h.dataset.editing) return;
  h.dataset.editing = "1";
  const before = head.innerHTML;
  head.innerHTML = `<form class="plant-form" id="plant-form"><input id="plant-input" maxlength="80" placeholder="e.g. Demo assembly plant" value="${esc(S.plant || "")}" aria-label="Plant name">
    <button class="btn btn-sm btn-primary" type="submit">Save</button><button class="btn btn-sm" type="button" id="plant-cancel">Cancel</button></form>`;
  const input = document.getElementById("plant-input");
  input.focus(); input.select();
  const close = () => { head.innerHTML = before; delete document.getElementById("plant-name").dataset.editing; el("plant-edit").onclick = editPlantName; showPlant({ name: S.plant }); };
  el("plant-cancel").onclick = close;
  input.onkeydown = (e) => { if (e.key === "Escape") close(); };
  document.getElementById("plant-form").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const r = await api("plant", { method: "PUT", body: { name: input.value } });
      S.plant = r.name;
      toast(r.name ? `Plant renamed: ${r.name}` : "Plant name cleared");
      close();
    } catch (err) { toast(err.message, true); }
  };
}
function feedItem(e) {
  const cls = { error: "crit", warning: "warn", context: "primary", aggregation: "good", mcp: "violet", ingest: "", adapters: "primary", functions: "violet", simulators: "warn", binding: "good", alarm: "warn" }[e.kind] || "";
  return `<li><time>${hm(e.at)}</time><span class="badge ${cls}">${esc(e.kind)}</span><span>${esc(e.message)}</span></li>`;
}
function renderJobs(el, jobs) {
  if (!el) return;
  if (!jobs.length) { el.innerHTML = '<div class="empty">No jobs</div>'; return; }
  el.innerHTML = `<table><thead><tr><th>Job</th><th>Status</th><th style="width:22%">Progress</th><th>Detail</th><th>Started</th></tr></thead><tbody>
  ${jobs.map((j) => `<tr><td>${esc(j.title)} <span class="faint mono small">${j.id}</span></td><td>${statusBadge(j.status)}</td>
    <td><div class="progress"><div style="width:${Math.round((j.progress || 0) * 100)}%"></div></div></td>
    <td class="muted small">${esc(j.message)}</td><td class="muted small">${ago(j.created_at)}</td></tr>`).join("")}</tbody></table>`;
}
function archSVG(st, aggs, rules, narrow) {
  // every block is a link: providers → context, sources → binding health of that source,
  // KPIs and alarm rules → their detail, More → the full lists, outputs → API, MCP and MQTT pages.
  // Wide screens read left to right; narrow screens get the same blocks stacked top to bottom.
  const en = (k) => (st.adapters[k] || []).filter((a) => a.enabled);
  const ctx = en("context"), src = en("source");
  const all = aggs || [], alr = rules || [];
  const trunc = (s, n = 24) => (s.length > n ? s.slice(0, n - 1) + "…" : s);
  const link = (href, label, inner) => `<a class="arch-link" href="${esc(href)}" aria-label="${esc(label)}"><title>${esc(label)}</title>${inner}</a>`;
  const list = (items, x, y, w, empty, hrefOf, verb) => {
    const n = Math.floor((w - 30) / 5.6);
    if (!items.length) return link("#/adapters", empty, `<rect class="blk" x="${x}" y="${y}" width="${w}" height="26" rx="3" stroke-dasharray="3 3"/><text class="lbl" x="${x + w / 2}" y="${y + 17}" text-anchor="middle">${empty}</text>`);
    const k = items.length > 5 ? 4 : items.length;      // up to five shown; past that four and "N more"
    return items.slice(0, k).map((a, i) => link(hrefOf(a), `${verb} ${a.name}`, `<rect class="blk" x="${x}" y="${y + i * 32}" width="${w}" height="26" rx="3"/>
      <rect x="${x + 7}" y="${y + i * 32 + 9}" width="8" height="8" fill="#1f8a3c" rx="1.5"/>
      <text x="${x + 22}" y="${y + i * 32 + 17}" font-weight="500">${esc(trunc(a.name, n))}</text>`)).join("")
      + (items.length > k ? link("#/adapters", "All adapters", `<text class="lbl" x="${x + w / 2}" y="${y + k * 32 + 10}" text-anchor="middle">${items.length - k} more</text>`) : "");
  };
  const arrow = (x1, y1, x2, y2, label, lx, ly) => `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="#8fa2a8" stroke-width="1.2" marker-end="url(#ah)"/>
    ${label ? `<text class="lbl" x="${lx}" y="${ly}" text-anchor="${narrow ? "start" : "middle"}">${label}</text>` : ""}`;
  const box = (href, x, y, w, h, title, sub) => link(href, title, `<rect class="blk" x="${x}" y="${y}" width="${w}" height="${h}" rx="3"/>
    <text x="${x + 8}" y="${y + 17}" font-weight="600">${title}</text><text class="lbl" x="${x + 8}" y="${y + 31}">${sub}</text>`);
  const meta = (d) => [d.type === "derived" ? "formula" : d.function, d.window ? windowText(d.window) : "", d.group_by && d.group_by !== "none" ? `by ${d.group_by}` : ""].filter(Boolean).join(" · ");
  const SEVC = { critical: ["#c4232b", "#fff"], high: ["#e06a00", "#fff"], medium: ["#e0b000", "#2b2100"], low: ["#2a7fb8", "#fff"] };
  const sevMark = (sev, x, y) => { const [bg, fg] = SEVC[sev] || ["#8fa2a8", "#fff"]; return `<rect x="${x}" y="${y}" width="14" height="14" rx="2.5" fill="${bg}"/><text x="${x + 7}" y="${y + 10.5}" text-anchor="middle" style="fill:${fg};font:600 9.5px var(--mono)">${(sev || "?")[0].toUpperCase()}</text>`; };
  const moreBtn = (href, label, x, y, w, text) => link(href, label, `<rect class="blk more" x="${x}" y="${y}" width="${w}" height="26" rx="3"/><text x="${x + w / 2}" y="${y + 17}" text-anchor="middle" font-weight="600" class="more-t">${text}</text>`);
  const CORE_H = 440;
  // the AISEAM block: the first four aggregations and the first three alarm rules, each list with More
  const core = (x, y, w) => {
    const ix = x + 12, iw = w - 24, chars = Math.floor((iw - 18) / 5.7), top = all.slice(0, 4), rest = all.length - top.length;
    const kpis = top.map((a, i) => {
      const d = a.definition || {}, yy = y + 46 + i * 46;
      return link(`#/aggregations/${encodeURIComponent(a.name)}`, `Open ${d.title || a.name}`, `<rect class="blk" x="${ix}" y="${yy}" width="${iw}" height="40" rx="3"/>
        <text x="${ix + 9}" y="${yy + 17}" font-weight="600">${esc(trunc(d.title || a.name, chars))}</text>
        <text class="lbl" x="${ix + 9}" y="${yy + 32}">${esc(trunc(meta(d), chars + 5))}</text>`);
    }).join("") || link("#/aggregations?new=1", "New aggregation", `<rect class="blk" x="${ix}" y="${y + 46}" width="${iw}" height="40" rx="3" stroke-dasharray="3 3"/><text class="lbl" x="${x + w / 2}" y="${y + 70}" text-anchor="middle">No aggregations yet: add one</text>`);
    const my = y + 232;
    const more = rest > 0 ? moreBtn("#/aggregations", `All ${all.length} aggregations`, ix, my, iw, `More (${rest})`) : moreBtn("#/aggregations?new=1", "New aggregation", ix, my, iw, "+ New aggregation");
    const inForce = alr.reduce((n, r) => n + (r.active || 0), 0);
    const ay = y + 284, atop = alr.slice(0, 3), arest = alr.length - atop.length;
    const alarms = atop.map((r, i) => {
      const d = r.definition || {}, yy = ay + i * 40, n = r.active || 0;
      return link(`#/alarms/rules/${encodeURIComponent(r.name)}`, `Open ${d.title || r.name}`, `<rect class="blk" x="${ix}" y="${yy}" width="${iw}" height="34" rx="3"/>
        ${sevMark(d.severity, ix + 7, yy + 6)}
        <text x="${ix + 27}" y="${yy + 15}" font-weight="600">${esc(trunc(d.title || r.name, chars - 4))}</text>
        <text class="lbl" x="${ix + 27}" y="${yy + 28}">${esc(trunc(r.condition_text || "", chars - 14))}</text>
        <text x="${ix + iw - 8}" y="${yy + 28}" text-anchor="end" style="font-size:11px;${n ? "fill:#9b1f1c;font-weight:600" : "fill:#77898f"}">${n ? `${n} in force` : "none in force"}</text>`);
    }).join("") || link("#/alarms/rules?new=1", "New alarm rule", `<rect class="blk" x="${ix}" y="${ay}" width="${iw}" height="34" rx="3" stroke-dasharray="3 3"/><text class="lbl" x="${x + w / 2}" y="${ay + 21}" text-anchor="middle">No alarm rules yet: add one</text>`);
    const amore = arest > 0 ? moreBtn("#/alarms/rules", `All ${alr.length} alarm rules`, ix, ay + 120, iw, `More (${arest})`) : moreBtn("#/alarms/rules?new=1", "New alarm rule", ix, ay + 120, iw, "+ New alarm rule");
    return `<rect x="${x}" y="${y}" width="${w}" height="${CORE_H}" fill="#eef5f7" stroke="#0b3a4a" stroke-width="1.2" rx="4"/>
      ${link("#/", "Overview", `<path d="M${x + 0.6},${y + 22} V${y + 4} a3.4,3.4 0 0 1 3.4,-3.4 H${x + w - 4} a3.4,3.4 0 0 1 3.4,3.4 V${y + 22} z" fill="#0b3a4a"/>
      <text x="${x + 9}" y="${y + 15}" font-weight="600" style="fill:#ffffff">AISEAM</text>`)}
      ${link("#/aggregations", "All aggregations", `<text class="lbl" x="${ix}" y="${y + 39}" style="font-weight:600;fill:#46595f">Aggregations · ${all.length}</text>`)}
      ${kpis}${more}
      <line x1="${ix}" y1="${y + 268}" x2="${ix + iw}" y2="${y + 268}" stroke="#b7cfd7"/>
      ${link("#/alarms", "Alarms in force", `<text class="lbl" x="${ix}" y="${y + 277}" style="font-weight:600;fill:#46595f">Alarm rules · ${alr.length}</text>
        <text x="${ix + iw}" y="${y + 277}" text-anchor="end" style="font-size:11px;${inForce ? "fill:#9b1f1c;font-weight:600" : "fill:#77898f"}">${inForce ? `${inForce} alarms in force` : "no alarm in force"}</text>`)}
      ${alarms}${amore}`;
  };
  const marker = `<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#8fa2a8"/></marker></defs>`;
  const ctxList = (x, y, w) => list(ctx, x, y, w, "none enabled", () => "#/context", "Browse the context from");
  const srcList = (x, y, w) => list(src, x, y, w, "none enabled", (a) => `#/binding?source=${encodeURIComponent(a.name)}`, "Binding health of");
  const mqttOn = st.alarms && st.alarms.mqtt ? st.alarms.mqtt : { enabled: false, connected: false };
  const mqttSub = mqttOn.enabled ? (mqttOn.connected ? "alarm topics, retained" : "alarm topics · not connected") : "alarm topics · off";
  if (narrow) {
    const shown = (n) => (n > 5 ? 4 : n);
    const rows = Math.max(shown(ctx.length), shown(src.length), 1);
    const iy = 22 + rows * 32 + (Math.max(ctx.length, src.length) > 5 ? 14 : 0), cy = iy + 30, oy = cy + CORE_H + 30;
    return `<svg class="arch" viewBox="0 0 360 ${oy + 66}" style="width:100%" role="group" aria-label="How AISEAM is wired">${marker}
      <text class="lbl" x="10" y="14">Context providers</text>${ctxList(10, 20, 165)}
      <text class="lbl" x="185" y="14">Time-series sources</text>${srcList(185, 20, 165)}
      ${arrow(92, iy, 92, cy - 2, "context", 98, iy + 18)}${arrow(267, iy, 267, cy - 2, "values", 273, iy + 18)}
      ${core(10, cy, 340)}
      ${arrow(64, cy + CORE_H, 64, oy - 2)}${arrow(180, cy + CORE_H, 180, oy - 2)}${arrow(296, cy + CORE_H, 296, oy - 2)}
      ${box("#/api", 10, oy, 108, 40, "REST API", "apps, dashboards")}
      ${box("#/mcp", 126, oy, 108, 40, "MCP server", "AI agents")}
      ${box("#/alarms/delivery", 242, oy, 108, 40, "MQTT", mqttOn.enabled ? (mqttOn.connected ? "alarm topics" : "not connected") : "off")}
      <text class="lbl" x="10" y="${oy + 56}">all three serve the alarms too</text>
    </svg>`;
  }
  const H = 22 + CORE_H + 12;
  return `<svg class="arch" viewBox="0 0 680 ${H}" style="width:100%" role="group" aria-label="How AISEAM is wired">${marker}
    <text class="lbl" x="10" y="16">Context providers</text>${ctxList(10, 22, 170)}
    <text class="lbl" x="10" y="176">Time-series sources</text>${srcList(10, 182, 170)}
    ${core(228, 22, 220)}
    <text class="lbl" x="500" y="76">Outputs</text>
    ${box("#/api", 500, 82, 172, 40, "REST API", "static and generated routes")}
    <text class="lbl" x="500" y="138">for apps, dashboards, reports</text>
    ${box("#/mcp", 500, 182, 172, 40, "MCP server", "tools for AI agents")}
    <text class="lbl" x="500" y="238">for assistants and agents</text>
    ${box("#/alarms/delivery", 500, 336, 172, 40, "MQTT", esc(mqttSub))}
    <text class="lbl" x="500" y="392">for SCADA, MES, notifications</text>
    ${arrow(180, 36, 226, 70, "context", 196, 30)}
    ${arrow(180, 196, 226, 196, "values", 203, 188)}
    ${arrow(448, 102, 498, 102)}${arrow(448, 202, 498, 202)}
    ${arrow(448, 356, 498, 356, "alarms", 473, 348)}
  </svg>`;
}

/* ================================================================== ADAPTERS (plug and play) */
const KIND = {
  context: { title: "Context providers", sub: "Where the plant structure comes from: tree, levels, naming, signal metadata. Several can be merged.", add: "Add context provider" },
  source: { title: "Time-series sources", sub: "Where the values come from. Each leaf is bound to the first enabled source, top to bottom, that can serve it.", add: "Add source" },
};
async function pageAdapters() {
  app.innerHTML = `
  <div class="page-head"><div><h1>Adapters</h1>
    <div class="sub">Plug and play: choose where the context comes from and where the values come from. Changes apply on the next cycle, without restarting; affected aggregations recompute their history by themselves.</div></div>
    <div class="actions"><button class="btn" id="reload-types">${ICON.refresh} Reload adapter plugins</button></div></div>
  <div class="grid cols-2" id="kinds"></div>
  <div class="grid cols-2" style="margin-top:8px">
    <div class="card"><div class="card-head"><h2>Binding report</h2><span class="faint small" id="bind-sum"></span></div><div id="binding"></div></div>
    <div class="stack">
      <div class="card"><div class="card-head"><h2>Simulated plant</h2><span class="faint small">PoC only</span></div><div class="card-body" id="sims"></div></div>
      <div class="card"><div class="card-head"><h2>Ingestion</h2></div><div class="card-body" id="ingest"></div></div>
    </div>
  </div>`;
  let types = [];
  const loadTypes = async () => { types = (await api("adapters/types")).types; };
  el("reload-types").onclick = async () => {
    const r = await api("adapters/types/reload", { method: "POST" });
    toast(`${r.types} adapter types loaded${r.errors.length ? " — errors: " + r.errors.join("; ") : ""}`, r.errors.length);
    await loadTypes(); load();
  };
  await loadTypes();
  const typeOf = (kind, id) => types.find((t) => t.kind === kind && t.type === id) || { label: id, standard: "" };
  const load = async () => {
    const inst = await api("adapters");
    el("kinds").innerHTML = ["context", "source"].map((k) => `
      <div class="card"><div class="card-head"><div><h2>${KIND[k].title}</h2><div class="small muted">${KIND[k].sub}</div></div></div>
        <div class="adapter-list">${inst[k].map((a, i) => adapterRow(a, i, inst[k].length, k)).join("") || '<div class="empty">None configured</div>'}</div>
        <div class="card-body" style="padding-top:8px"><button class="btn btn-sm" data-add="${k}">${ICON.plus} ${KIND[k].add}</button></div></div>`).join("");
    const bind = await api("context/binding");
    let hmap = {};
    try { (await api("binding/health")).rows.forEach((r) => { hmap[r.path] = r; }); } catch { hmap = {}; }
    const ans = (p) => { const r = hmap[p] || hmap[p.split("/").slice(0, -1).join("/")]; return r ? `${lamp(r.state)} <span class="code-cell st-${r.state}">${esc(r.code || "")}</span>` : '<span class="faint">—</span>'; };
    const s = bind.summary;
    setText("bind-sum", `${s.bound}/${s.leaves} leaves bound`);
    el("binding").innerHTML = `
      <div class="card-body" style="padding-bottom:8px">${Object.entries(s.per_source).map(([n, v]) => `<span class="badge primary" style="margin-right:6px">${esc(n)}: ${v}</span>`).join("") || '<span class="faint">no source bound anything</span>'}
        ${s.unbound ? `<span class="badge warn">unbound: ${s.unbound}</span>` : ""}</div>
      ${Object.entries(bind.errors || {}).map(([k, e]) => `<div class="msg err" style="margin:0 16px 8px"><span class="ico">!</span>${esc(k)}: ${esc(e)}</div>`).join("")}
      ${bind.unbound.length ? `<div class="card-body" style="padding-top:0">${bind.unbound.slice(0, 8).map((u) => `<div class="msg warn"><span class="ico">!</span><span><span class="mono small">${esc(u.path)}</span>: ${esc(u.code ? u.code + ", " : "")}${esc(u.reason)}</span></div>`).join("")}</div>` : ""}
      <div class="table-wrap" style="max-height:330px"><table><thead><tr><th>Series</th><th>Source</th><th>Answer</th><th>Point on the source</th><th>Unit</th></tr></thead><tbody>
      ${bind.series.map((x) => `<tr><td class="mono small nowrap">${esc(tail(x.path, 4))}</td><td><span class="badge">${esc(x.source)}</span></td><td class="nowrap">${ans(x.path)}</td><td class="mono small clip" title="${esc(JSON.stringify(x.address))}"><a href="#/binding/mapping?path=${encodeURIComponent(x.node_path || x.path)}">${esc((x.point && x.point.label) || JSON.stringify(x.address))}</a></td><td>${esc(x.unit || "—")}</td></tr>`).join("")}
      </tbody></table></div>`;
    el("kinds").onclick = async (e) => {
      const t = e.target.closest("[data-act]"), add = e.target.closest("[data-add]");
      if (add) return pickType(add.dataset.add, types, load);
      if (!t) return;
      const id = t.dataset.id, a = [...inst.context, ...inst.source].find((x) => x.id === id);
      try {
        if (t.dataset.act === "toggle") { await api(`adapters/${id}`, { method: "PUT", body: { enabled: !a.enabled } }); toast(`${a.enabled ? "Disabled" : "Enabled"} ${a.name}: re-binding`); }
        if (t.dataset.act === "up" || t.dataset.act === "down") await api(`adapters/${id}/move`, { method: "POST", body: { delta: t.dataset.act === "up" ? -1 : 1 } });
        if (t.dataset.act === "test") { t.disabled = true; const r = await api(`adapters/${id}/test`, { method: "POST" }); toast(`${a.name}: ${r.ok ? "ok" : "failed"} — ${r.detail}`, !r.ok); }
        if (t.dataset.act === "edit") return openAdapterForm(typeOf(a.kind, a.type), a, load);
        if (t.dataset.act === "remove") { if (!confirm(`Remove "${a.name}"?`)) return; await api(`adapters/${id}`, { method: "DELETE" }); toast(`Removed ${a.name}`); }
      } catch (err) { toast(err.message, true); }
      load();
    };
  };
  const loadSims = async () => {
    const box = document.getElementById("sims");
    if (!box) return;   // the page was left while loading
    try {
      const r = await api("sim/systems");
      box.innerHTML = `<div class="sim-grid">${r.systems.map((s) => `<div class="row small"><span class="dot ${s.up ? "ok" : "err"}"></span><b>${esc(s.label)}</b><span class="spacer"></span><span class="mono faint">${esc(s.url)}</span></div>`).join("")}</div>
        <div class="divider"></div>
        <div class="row wrap"><span>robot-9 (line-2 / cell-2) is <b>${r.state.robot9 ? "in" : "not in"}</b> the plant.</span><span class="spacer"></span>
          <button class="btn btn-sm ${r.state.robot9 ? "" : "btn-primary"}" id="r9">${r.state.robot9 ? "Remove robot-9" : "Add robot-9"}</button></div>
        <div class="small muted" style="margin-top:6px">Changes every simulated system at once: whichever context provider is active, AISEAM sees the new asset, binds it and recomputes the affected aggregations.</div>`;
      el("r9").onclick = async () => { await api("sim/robot-9", { method: "POST", body: { visible: !r.state.robot9 } }); toast(`robot-9 ${r.state.robot9 ? "removed" : "added"}: watch the Activity feed`); loadSims(); };
    } catch (e) { box.innerHTML = `<div class="msg warn"><span class="ico">!</span>${esc(e.message)}</div>`; }
  };
  const loadIngest = async () => {
    const s = await api("settings");
    el("ingest").innerHTML = `<div class="form-grid">
      <label class="field"><span>Cycle (seconds)</span><input id="i-int" type="number" min="2" value="${s.interval_s}"><small>How often to refresh the context and read new points</small></label>
      <label class="field"><span>Initial history (hours)</span><input id="i-bf" type="number" min="1" value="${s.initial_backfill_h}"><small>History read for a newly bound stream</small></label>
      <label class="field"><span>Maximum gap (seconds)</span><input id="i-gap" type="number" min="10" value="${s.max_gap_s}"><small>A longer gap does not count in time-weighted averages</small></label>
      <div class="field" style="align-self:end"><button class="btn btn-primary" id="i-save">Save</button></div></div>`;
    el("i-save").onclick = async () => {
      await api("settings", { method: "PUT", body: { interval_s: +document.getElementById("i-int").value, initial_backfill_h: +document.getElementById("i-bf").value, max_gap_s: +document.getElementById("i-gap").value } });
      toast("Ingestion settings saved");
    };
  };
  loadIngest();
  every(5000, () => { load(); loadSims(); });
}
function adapterRow(a, i, n, kind) {
  // lamp: the last connection test if there is one, otherwise what the adapter is doing right now
  const live = !a.enabled ? null : kind === "context" ? (a.error ? "err" : a.nodes ? "ok" : null)
    : a.bound ? "ok" : null;
  const test = a.test ? `<span class="dot ${a.test.ok ? "ok" : "err"}" title="${esc(a.test.detail)}"></span>`
    : `<span class="dot ${live || ""}" title="${live === "ok" ? "working" : live === "err" ? "failing" : "not tested"}"></span>`;
  const stat = kind === "source" ? `${a.bound} leaves bound`
    : a.error ? `<span style="color:var(--crit-ink)">${esc(a.error.slice(0, 80))}</span>` : `${a.nodes} nodes`;
  return `<div class="adapter ${a.enabled ? "" : "off"}">
    <div class="prio"><button class="icon-btn" data-act="up" data-id="${a.id}" ${i === 0 ? "disabled" : ""} title="Higher priority">▲</button><button class="icon-btn" data-act="down" data-id="${a.id}" ${i === n - 1 ? "disabled" : ""} title="Lower priority">▼</button></div>
    <div class="grow"><div class="row">${test}<b>${esc(a.name)}</b></div>
      <div class="small muted">${esc(a.type_label)} <span class="faint">· ${esc(a.standard || "")}</span></div>
      <div class="small faint">${a.enabled ? stat : "disabled"}</div></div>
    <div class="row">
      <label class="switch" title="${a.enabled ? "Disable" : "Enable"}"><input type="checkbox" ${a.enabled ? "checked" : ""} data-act="toggle" data-id="${a.id}"><i></i></label>
      <button class="icon-btn" data-act="test" data-id="${a.id}" title="Test connection">${ICON.plug}</button>
      <button class="icon-btn" data-act="edit" data-id="${a.id}" title="Configure">${ICON.edit}</button>
      <button class="icon-btn" data-act="remove" data-id="${a.id}" title="Remove">${ICON.trash}</button></div></div>`;
}
function pickType(kind, types, done) {
  const root = document.getElementById("modal-root");
  const list = types.filter((t) => t.kind === kind);
  root.innerHTML = `<div class="modal-backdrop"><div class="modal" style="width:min(760px,100%)">
    <div class="modal-head"><h2>${KIND[kind].add}</h2><button class="icon-btn" id="x">${ICON.close}</button></div>
    <div class="card-body type-list">${list.map((t) => `<button class="type-card" data-type="${esc(t.type)}"><div class="row"><b>${esc(t.label)}</b><span class="spacer"></span>${t.plugin ? `<span class="badge violet">plugin · ${esc(t.plugin)}</span>` : ""}<span class="badge">${esc(t.standard)}</span></div>
      <div class="small muted" style="margin-top:4px;text-align:left">${esc(t.description)}</div></button>`).join("")}</div></div></div>`;
  el("x").onclick = () => (root.innerHTML = "");
  root.querySelector(".type-list").onclick = (e) => { const b = e.target.closest("[data-type]"); if (b) openAdapterForm(list.find((t) => t.type === b.dataset.type), null, done); };
}
function configInput(f, v) {
  const id = `cf-${f.name}`;
  const val = v === undefined || v === null ? (f.default ?? "") : v;
  let input;
  if (f.type === "boolean") input = `<select id="${id}"><option value="true" ${val === true ? "selected" : ""}>yes</option><option value="false" ${val !== true ? "selected" : ""}>no</option></select>`;
  else if (f.type === "select") input = `<select id="${id}">${(f.options || []).map((o) => `<option ${o === val ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
  else if (f.type === "json" || f.type === "text") input = `<textarea id="${id}" rows="${f.type === "text" ? 12 : 3}">${esc(typeof val === "string" ? val : JSON.stringify(val))}</textarea>`;
  else input = `<input id="${id}" type="${f.type === "password" ? "password" : f.type === "integer" || f.type === "number" ? "number" : "text"}" value="${esc(val)}" ${f.type === "number" ? 'step="any"' : ""}>`;
  const when = f.show_if ? ` data-show-if='${esc(JSON.stringify(f.show_if))}'` : "";
  return `<label class="field ${f.type === "json" || f.type === "text" ? "full" : ""}"${when}><span>${esc(f.label)}${f.required ? " *" : ""}</span>${input}${f.description ? `<small>${esc(f.description)}</small>` : ""}</label>`;
}
/* fields that apply only to some choices (e.g. the S3 settings when storage = s3) show only then */
function syncShowIf(root) {
  root.querySelectorAll("[data-show-if]").forEach((lab) => {
    const cond = JSON.parse(lab.dataset.showIf);
    lab.style.display = Object.entries(cond).every(([k, v]) => { const i = document.getElementById(`cf-${k}`); return !i || String(i.value) === String(v); }) ? "" : "none";
  });
}
function openAdapterForm(type, item, done) {
  const root = document.getElementById("modal-root");
  const cfg = item ? item.config : {};
  root.innerHTML = `<div class="modal-backdrop"><div class="modal" style="width:min(820px,100%)">
    <div class="modal-head"><div><h2>${item ? `Configure ${esc(item.name)}` : `New ${esc(type.label)}`}</h2><div class="small muted">${esc(type.description)} · <span class="faint">${esc(type.standard)}</span></div></div><button class="icon-btn" id="x">${ICON.close}</button></div>
    <div class="card-body"><div class="form-grid">
      <label class="field"><span>Name</span><input id="cf-__name" value="${esc(item ? item.name : type.label)}"></label>
      <label class="field"><span>Enabled</span><select id="cf-__enabled"><option value="true">yes</option><option value="false" ${item && !item.enabled ? "selected" : ""}>no</option></select></label>
      ${type.config.map((f) => configInput(f, cfg[f.name])).join("")}
    </div><div id="cf-test" style="margin-top:6px"></div></div>
    <div class="modal-foot"><span class="faint small" style="margin-right:auto">Defaults point at the simulated plant. Templates: {asset}, {signal}, {path}, {name}, {parent}, {level.line}, provider attributes…</span>
      <button class="btn" id="cf-try">${ICON.plug} Test</button><button class="btn" id="cancel">Cancel</button><button class="btn btn-primary" id="cf-save">${item ? "Save" : "Add"}</button></div></div></div>`;
  const close = () => (root.innerHTML = "");
  el("x").onclick = close;
  el("cancel").onclick = close;
  syncShowIf(root);
  root.querySelector(".form-grid").addEventListener("change", () => syncShowIf(root));
  const read = () => {
    const out = {};
    type.config.forEach((f) => {
      const v = document.getElementById(`cf-${f.name}`).value;
      out[f.name] = f.type === "boolean" ? v === "true" : f.type === "integer" ? (v === "" ? null : parseInt(v, 10)) : f.type === "number" ? (v === "" ? null : +v) : v;
    });
    return out;
  };
  el("cf-try").onclick = async () => {
    const box = document.getElementById("cf-test");
    box.innerHTML = '<div class="faint small">Testing…</div>';
    const r = await api("adapters/test-config", { method: "POST", body: { kind: type.kind, type: type.type, config: read(), id: item ? item.id : null } });
    box.innerHTML = `<div class="msg ${r.ok ? "ok" : "err"}"><span class="ico">${r.ok ? "✓" : "✕"}</span><span>${esc(r.detail)} <span class="faint">· ${r.ms} ms</span></span></div>`;
  };
  el("cf-save").onclick = async () => {
    const body = { name: document.getElementById("cf-__name").value, enabled: document.getElementById("cf-__enabled").value === "true", config: read() };
    try {
      if (item) await api(`adapters/${item.id}`, { method: "PUT", body });
      else await api("adapters", { method: "POST", body: { ...body, kind: type.kind, type: type.type } });
      toast(`${item ? "Saved" : "Added"} ${body.name}: AISEAM re-binds on the next cycle`);
      close(); done();
    } catch (e) { toast(e.message, true); }
  };
}

/* ================================================================== CONTEXT EXPLORER */
async function pageContext(_parts, params) {
  const [tree, schema, bnd] = await Promise.all([api("context/tree?depth=10"), api("context/schema"), api("context/binding")]);
  const ctxs = schema.contexts || [];
  const srcs = Object.entries((bnd.summary || {}).per_source || {});
  // which adapters are plugged in right now: the page does not assume any of them
  const inUse = (items, none) => (items.length ? items.join("") : `<span class="faint">${none}</span>`);
  app.innerHTML = `
  <div class="page-head"><div><h1>Context</h1><div class="sub">The plant as one tree, merged from the context providers in use. Each signal's fields, units and history come from the time-series source it is bound to.</div>
    <div class="in-use">
      <span class="in-use-k">Context ${ctxs.length === 1 ? "provider" : "providers"} in use</span>${inUse(ctxs.map((c) => `<a class="badge" href="#/adapters">${esc(c.name)}</a>`), "none")}
      <span class="in-use-k">Time-series ${srcs.length === 1 ? "source" : "sources"} in use</span>${inUse(srcs.map(([nm, n]) => `<a class="badge" href="#/binding/mapping?source=${encodeURIComponent(nm)}" title="${n} signals bound">${esc(nm)} <span class="faint">${n}</span></a>`), "none")}
      <a class="small" href="#/adapters">Change in Adapters</a></div></div></div>
  <div class="split">
    <div class="card"><div class="card-body" style="padding-bottom:0"><div class="search">${ICON.search}<input id="q" placeholder="Search by name, path or attribute"></div></div>
      <div class="tree" id="tree"></div></div>
    <div id="detail"><div class="card card-body empty">Select a node in the tree</div></div>
  </div>`;
  const open = new Set();
  const sel = params.path || "";
  const expandTo = (p) => { const parts = p.split("/"); for (let i = 1; i <= parts.length; i++) open.add(parts.slice(0, i).join("/")); };
  if (sel) expandTo(sel); else (tree.children || []).forEach(function walk(n) { if (["enterprise", "site", "area"].includes(n.kind)) { open.add(n.path); (n.children || []).forEach(walk); } });
  const kindIcon = (k) => `<i class="kind-icon ${k === "measurement" ? "measurement" : k === "state" ? "state" : k === "asset" ? "asset" : "struct"}"></i>`;
  const renderTree = (q) => {
    const rows = [];
    const match = (n) => !q || n.path.toLowerCase().includes(q) || (n.children || []).some(match);
    (function walk(nodes, depth) {
      nodes.forEach((n) => {
        if (!match(n)) return;
        const kids = n.children || [];
        const isOpen = open.has(n.path) || !!q;
        const leaf = n.kind === "measurement" || n.kind === "state";
        rows.push(`<div class="tree-node ${n.path === sel ? "sel" : ""}" data-path="${esc(n.path)}" style="padding-left:${10 + depth * 14}px">
          <span class="tw" data-toggle="${esc(n.path)}">${kids.length ? (isOpen ? "▾" : "▸") : ""}</span>${kindIcon(n.kind)}<span>${esc(n.name)}</span>
          <span class="k">${leaf ? (n.unbound ? '<span style="color:var(--warn-ink)">unbound</span>' : "") : n.series}</span></div>`);
        if (isOpen) walk(kids, depth + 1);
      });
    })(tree.children || [], 0);
    el("tree").innerHTML = rows.join("") || '<div class="empty">The context is empty: check the Adapters page</div>';
  };
  renderTree("");
  el("q").oninput = (e) => renderTree(e.target.value.trim().toLowerCase());
  el("tree").onclick = (e) => {
    const tg = e.target.closest("[data-toggle]");
    if (tg && tg.textContent) { const p = tg.dataset.toggle; open.has(p) ? open.delete(p) : open.add(p); renderTree(document.getElementById("q").value.trim().toLowerCase()); return; }
    const n = e.target.closest(".tree-node");
    if (n) location.hash = `#/context?path=${encodeURIComponent(n.dataset.path)}`;
  };
  if (sel) await renderNode(sel, ctxs);
}

async function renderNode(path, ctxs) {
  const n = await api(`context/tree?path=${encodeURIComponent(path)}&depth=1`);
  const det = document.getElementById("detail");
  const crumbs = path.split("/").map((p, i, a) => `<a href="#/context?path=${encodeURIComponent(a.slice(0, i + 1).join("/"))}">${esc(p)}</a>`).join(" / ");
  const isLeaf = n.kind === "measurement" || n.kind === "state";
  const parts = path.split("/");
  const lv = S.levels.length ? S.levels : ["enterprise", "site", "area", "line", "cell", "asset"];
  const generic = isLeaf && parts.length === lv.length + 1 ? [...parts.slice(0, 3), ...parts.slice(3, lv.length).map(() => "+"), parts[parts.length - 1]].join("/") : `${path}/#`;
  const ctxName = (id) => (ctxs.find((c) => c.id === id) || {}).name || id;
  const attrs = Object.entries(n.attributes || {}).filter(([k]) => k !== "source_hint");
  det.innerHTML = `
    <div class="card"><div class="card-body">
      <div class="small muted" style="margin-bottom:6px">${crumbs}</div>
      <div class="row wrap"><h1 style="font-size:19px">${esc(n.name)}</h1><span class="badge primary">${esc(n.kind)}</span>${n.context ? `<span class="badge">from ${esc(ctxName(n.context))}</span>` : ""}
        <span class="spacer"></span>
        <a class="btn btn-sm" href="#/aggregations?new=1&select=${encodeURIComponent(isLeaf ? path : path + "/#")}">${ICON.plus} Aggregation on this node</a>
        ${isLeaf ? `<a class="btn btn-sm" href="#/aggregations?new=1&select=${encodeURIComponent(generic)}">On every asset</a>` : ""}
        ${isLeaf ? `<a class="btn btn-sm" href="#/alarms/rules?new=1&select=${encodeURIComponent(path)}" title="Alarm when this signal crosses a limit">Alarm on this signal</a>` : ""}</div>
      <dl class="kv kv-wide" style="margin-top:6px">
        <dt>Path</dt><dd class="mono">${esc(path)}</dd>
        ${n.id ? `<dt>Node id</dt><dd class="mono small">${esc(n.id)}</dd>` : ""}
        <dt>Series below</dt><dd>${n.series}</dd>
        <dt>Generic selector</dt><dd>${copyLine(generic)}</dd>
        ${attrs.map(([k, v]) => `<dt class="mono small">${esc(k)}</dt><dd class="mono small">${esc(typeof v === "object" ? JSON.stringify(v) : v)}</dd>`).join("")}
      </dl>
      ${n.unbound ? `<div class="msg warn" style="margin-top:6px"><span class="ico">!</span>Not bound to any source: ${esc(n.unbound)}</div>` : ""}
      ${isLeaf ? `<div id="leaf-answer" style="margin-top:6px"></div>` : ""}
    </div></div>
    <div id="node-body" class="stack" style="margin-top:8px"></div>`;
  const body = document.getElementById("node-body");
  if (isLeaf) {
    try {
      const h = await api(`binding/health/leaf?path=${encodeURIComponent(path)}`);
      const r = h.row;
      el("leaf-answer").innerHTML = `<div class="row small" style="padding:3px 6px;background:var(--well);border:1px solid var(--rule)">${lamp(r.state)}
        <b>${esc(STATE_LABEL[r.state])}</b><span class="code-cell st-${r.state}">${esc(r.code || "")}</span><span class="faint">${r.ms != null ? num(r.ms) + " ms" : ""}</span>
        <span class="faint">${r.detail ? esc(r.detail) : ""}</span><span class="spacer"></span><a href="#/binding?path=${encodeURIComponent(path)}">Binding health</a></div>`;
    } catch { /* not probed yet */ }
  }
  if (!isLeaf) {
    body.innerHTML = `<div class="card"><div class="card-head"><h2>Children</h2></div><div class="table-wrap"><table><thead><tr><th>Name</th><th>Kind</th><th class="num">Series</th></tr></thead><tbody>
      ${(n.children || []).map((c) => `<tr class="clickable" onclick="location.hash='#/context?path=${encodeURIComponent(c.path)}'"><td>${esc(c.name)}</td><td><span class="badge">${esc(c.kind)}</span></td><td class="num">${c.series}</td></tr>`).join("")}
      </tbody></table></div></div>`;
    return;
  }
  const fields = n.fields || [];
  if (!fields.length) return;
  body.innerHTML = `
    <div class="card"><div class="card-head"><h2>Fields and binding</h2></div><div class="table-wrap"><table><thead><tr><th>Series</th><th>Source field</th><th>Type</th><th>Unit</th><th>Semantics</th><th>Source</th><th>Generated API</th></tr></thead><tbody>
      ${fields.map((f) => `<tr><td class="mono small">${esc(tail(f.path, 2))}</td><td class="mono">${esc(f.field)}</td><td>${esc(f.dtype)}</td><td>${esc(f.unit || "—")}</td><td>${f.semantics ? `<span class="badge warn">${esc(f.semantics)}</span>` : "—"}</td>
        <td><span class="badge primary">${esc(f.source || f.source_type)}</span><div class="mono small" title="${esc(JSON.stringify(f.address))}">${esc((f.point && f.point.label) || JSON.stringify(f.address))}</div>
          <a class="small" href="#/binding/mapping?path=${encodeURIComponent(f.node_path)}">How it is mapped</a></td>
        <td><a class="mono small" href="${API}/data/${esc(f.path)}?range=1h&max_points=20" target="_blank">/data/…/${esc(tail(f.path, 2))}</a></td></tr>`).join("")}
    </tbody></table></div></div>
    <div class="card"><div class="card-head"><h2>History from ${esc(fields[0].source || fields[0].source_type)}</h2>
      <div class="seg" id="rng">${["1h", "6h", "1d", "1w"].map((r) => `<button data-r="${r}" class="${r === "6h" ? "on" : ""}">${r}</button>`).join("")}</div></div>
      <div class="card-body"><div id="hist-chart" style="min-height:270px"></div><div id="hist-stats" class="small muted" style="margin-top:10px"></div></div></div>`;
  const load = async (rng) => {
    el("hist-chart").innerHTML = '<div class="empty">Reading from the source…</div>';
    let hs;
    try { hs = await Promise.all(fields.map((f) => api(`series/history?path=${encodeURIComponent(f.path)}&range=${rng}&max_points=400`))); }
    catch (e) { el("hist-chart").innerHTML = `<div class="msg err"><span class="ico">!</span>${esc(e.message)}</div>`; return; }
    const box = document.getElementById("hist-chart");
    if (!box) return;   // the page was left while loading
    if (n.kind === "state" && fields[0].dtype === "category") {
      Charts.band(box, { segments: hs[0].segments, height: 90 });
      const st = hs[0].stats;
      el("hist-stats").innerHTML = `${num(st.count)} raw samples · ${st.transitions} transitions · ` +
        Object.entries(st.states).map(([k, v]) => `${esc(k)} ${v.percent}%`).join(" · ");
    } else {
      Charts.line(box, { series: hs.map((h, i) => ({ name: short(fields[i].path) === n.name ? n.name : short(fields[i].path), points: h.points })), unit: fields[0].unit, height: 260, step: n.kind === "state" });
      el("hist-stats").innerHTML = hs.map((h, i) => h.stats ? `<b>${esc(short(fields[i].path))}</b>: ${num(h.raw_count)} raw points (${h.points.length} shown, LTTB) · min ${num(h.stats.min)} · avg ${num(h.stats.avg)} · max ${num(h.stats.max)}` : "").join("<br>");
    }
  };
  el("rng").onclick = (e) => {
    const b = e.target.closest("button"); if (!b) return;
    document.querySelectorAll("#rng button").forEach((x) => x.classList.toggle("on", x === b));
    load(b.dataset.r);
  };
  load("6h");
}

/* ================================================================== BINDING HEALTH */
function leafValue(r) {
  if (!r.value) return "—";
  const v = Object.values(r.value).find((x) => x != null);
  if (v == null) return "—";
  return typeof v === "number" ? `${num(v)}${r.unit ? " " + esc(r.unit) : ""}` : esc(String(v));
}
function ageText(r) { return r.last_ts ? ago(r.last_ts) : "—"; }
async function pageMapping(params) {
  app.innerHTML = `
  <div class="page-head"><div><h1>Binding</h1>
    <div class="sub">How the plant context is mapped onto the data sources: for every leaf the context declares, the source it is bound to, the exact point on that source and the series AISEAM builds from it.</div></div>
    <div class="actions"><a class="btn" href="#/adapters">Change sources</a></div></div>
  ${bindingTabs("mapping")}
  <div class="row wrap map-tools"><div class="chips" id="m-src"></div><span class="spacer"></span>
    <div class="search" style="width:240px">${ICON.search}<input id="m-q" placeholder="Filter by leaf or point"></div></div>
  <div class="split-r" style="margin-top:8px">
    <div class="stack" id="m-groups"><div class="empty">Loading…</div></div>
    <div class="stack map-side"><div class="card"><div class="card-head"><h2>Selected leaf</h2><div class="row"><span class="small faint" id="m-sel-path"></span><button class="btn btn-sm" id="m-edit" hidden>Edit mapping</button></div></div><div id="m-edit-box"></div><div id="m-detail"><div class="empty">Select a leaf to see how it is mapped</div></div></div></div>
  </div>`;
  const ui = { sel: params.path || null, source: params.source || "", q: "", map: null };
  const pt = (p) => (p && p.label) || "—";
  const ruleLine = (r) => `<span class="rule"><span class="rule-k">${esc(r.label)}</span><span class="rule-a">←</span><code>${esc(r.template || "—")}</code>${r.note ? `<span class="faint small">${esc(r.note)}</span>` : ""}</span>`;
  const fieldsCell = (r) => r.fields.length === 1
    ? `<span class="mono small">${esc(r.fields[0].field)}</span>`
    : `<span class="mono small">${r.fields.map((f) => esc(f.field)).join(", ")}</span> <span class="faint small">→ ${r.fields.length} series</span>`;
  const draw = () => {
    const m = ui.map; if (!m) return;
    const q = ui.q.toLowerCase();
    const match = (r) => !q || r.path.toLowerCase().includes(q) || pt(r.point).toLowerCase().includes(q);
    const chips = [["", "All", m.rows.length + m.unbound.length], ...(m.manual ? [["__manual", "Manual", m.manual]] : []), ...m.sources.map((x) => [x.name, x.name, x.leaves]), ...(m.unbound.length ? [["__unbound", "Not bound", m.unbound.length]] : [])];
    el("m-src").innerHTML = chips.map(([k, l, n]) => `<button class="chip ${ui.source === k ? "on" : ""}" data-src="${esc(k)}">${esc(l)}<span class="n">${n}</span></button>`).join("");
    const manualOnly = ui.source === "__manual";
    const groups = m.sources.filter((x) => !ui.source || manualOnly || ui.source === x.name).map((x) => {
      const rows = m.rows.filter((r) => r.source_id === x.id && match(r) && (!manualOnly || r.manual));
      if (manualOnly && !rows.length) return "";
      return `<div class="card"><div class="card-head"><div class="row" style="gap:8px"><b>${esc(x.name)}</b><span class="badge">${esc(x.type_label || x.type)}</span><span class="faint small">${esc(x.standard || "")}</span></div>
          <div class="row small"><span class="muted">${x.leaves} leaves</span><a href="#/binding?source=${encodeURIComponent(x.name)}">Health</a></div></div>
        <div class="rule-strip"><span class="small muted">Rule</span>${x.rule.length ? x.rule.map(ruleLine).join("") : '<span class="faint small">the source resolves the point itself</span>'}</div>
        ${rows.length ? `<div class="table-wrap"><table class="map-table"><thead><tr><th>Context leaf</th><th>Point on ${esc(x.name)}</th><th>Fields</th><th>Unit</th><th>Answer</th></tr></thead><tbody>
          ${rows.map((r) => `<tr class="clickable ${ui.sel === r.path ? "sel" : ""}" data-path="${esc(r.path)}">
            <td class="c-leaf"><div class="mono small nowrap" title="${esc(r.path)}">${esc(tail(r.path, 3))}</div><div class="faint small">${esc(r.context)}</div></td>
            <td class="mono small map-point c-point" title="${esc(JSON.stringify(r.address))}">${esc(pt(r.point))}${r.manual ? ' <span class="badge manual" title="Mapped by hand">manual</span>' : ""}</td>
            <td class="c-fields">${fieldsCell(r)}</td><td class="c-unit">${esc([...new Set(r.fields.map((f) => f.unit).filter(Boolean))].join(", ") || "—")}</td>
            <td class="nowrap c-ans">${r.state ? `${lamp(r.state)} <span class="code-cell st-${r.state}">${esc(r.code || "")}</span>` : '<span class="faint">—</span>'}</td></tr>`).join("")}
          </tbody></table></div>` : `<div class="empty">${q ? "No leaf matches the filter" : "No leaf is bound to this source"}</div>`}</div>`;
    });
    const unb = m.unbound.filter((u) => (!ui.source || ui.source === "__unbound" || (manualOnly && u.manual)) && (!q || u.path.toLowerCase().includes(q)));
    if (unb.length && (!ui.source || ui.source === "__unbound" || manualOnly)) {
      groups.push(`<div class="card"><div class="card-head"><div class="row" style="gap:8px">${lamp("unbound")}<b>Not bound</b></div><span class="small muted">${unb.length} leaves the context declares but no source serves</span></div>
        <div class="table-wrap"><table><thead><tr><th>Context leaf</th><th>Tried</th><th>Code</th><th>Why</th></tr></thead><tbody>
        ${unb.map((u) => `<tr class="clickable ${ui.sel === u.path ? "sel" : ""}" data-path="${esc(u.path)}"><td><div class="mono small nowrap">${esc(tail(u.path, 3))}</div><div class="faint small">${esc(u.context || "")}</div></td>
          <td>${esc(u.source || "—")}${u.manual ? ' <span class="badge manual">manual</span>' : ""}${u.point ? `<div class="mono small faint">${esc(pt(u.point))}</div>` : ""}</td><td class="code-cell st-unbound">${esc(u.code || "")}</td><td class="small">${esc(u.reason || "")}</td></tr>`).join("")}
        </tbody></table></div></div>`);
    }
    el("m-groups").innerHTML = groups.filter(Boolean).join("") || '<div class="card"><div class="empty">No source is enabled: add one in Adapters</div></div>';
  };
  const drawLeaf = async () => {
    const box = document.getElementById("m-detail");
    if (!box) return;
    setText("m-sel-path", ui.sel ? tail(ui.sel, 2) : "");
    const editBtn = document.getElementById("m-edit");
    if (editBtn) editBtn.hidden = true;
    if (!ui.editing) el("m-edit-box").innerHTML = "";
    if (!ui.sel) { box.innerHTML = '<div class="empty">Select a leaf to see how it is mapped</div>'; return; }
    let d;
    try { d = await api(`binding/map/leaf?path=${encodeURIComponent(ui.sel)}`); }
    catch (e) { box.innerHTML = `<div class="card-body"><div class="msg warn"><span class="ico">!</span>${esc(e.message)}</div></div>`; return; }
    if (!document.getElementById("m-detail")) return;
    ui.leaf = d;
    if (editBtn) { editBtn.hidden = !!ui.editing; editBtn.textContent = d.manual ? "Edit manual mapping" : "Edit mapping"; }
    const a = d.answer || {};
    const vars = Object.entries(d.variables || {});
    box.innerHTML = `<div class="map-flow">
      <div class="map-step"><div class="map-k">Context</div><div class="map-v">
        <div class="mono small map-path">${esc(d.path)}</div>
        <div class="small muted">${esc(d.kind)} · declared by ${esc(d.context)}</div>
        ${vars.length ? `<div class="map-vars">${vars.map(([k, v]) => `<span class="var"><span class="mono">{${esc(k)}}</span> = <b class="mono">${v == null ? '<span class="faint">missing</span>' : esc(String(v))}</b></span>`).join("")}</div>` : ""}</div></div>
      <div class="map-arrow"><span>${esc(d.source ? `bound to ${d.source}` : "not bound")}${d.manual ? ' <span class="badge manual">manual</span>' : ""}</span><span class="faint">${esc(d.why || "")}</span></div>
      ${d.rule.length ? `<div class="map-step"><div class="map-k">Rule</div><div class="map-v">${d.manual && d.manual.address ? '<div class="faint small">Not applied: the point below is set by hand</div>' : ""}${d.rule.map((r) => `<div class="map-rule"><span class="rule-k">${esc(r.label)}</span><code>${esc(r.template)}</code><span class="rule-a">→</span><b class="mono">${(r.values || []).filter((v) => v != null).map(esc).join(" | ") || '<span class="faint">not resolved</span>'}</b></div>`).join("")}</div></div>
      <div class="map-arrow"><span></span></div>` : ""}
      <div class="map-step"><div class="map-k">Point</div><div class="map-v">
        <div class="mono map-point-big">${esc(pt(d.point))}</div>
        ${d.point && d.point.parts ? `<dl class="kv kv-wide" style="margin-top:4px">${d.point.parts.map(([k, v]) => `<dt>${esc(k)}</dt><dd class="mono small">${esc(v)}</dd>`).join("")}</dl>` : ""}</div></div>
      ${d.fields.length ? `<div class="map-arrow"><span></span></div>
      <div class="map-step"><div class="map-k">Series</div><div class="map-v">${d.fields.map((f) => `<div class="map-rule"><span class="mono small">${esc(f.field)}</span><span class="rule-a">→</span><a class="mono small" href="#/context?path=${encodeURIComponent(d.path)}">${esc(tail(f.series, 2))}</a><span class="faint small">${esc(f.unit || "")} ${esc(f.dtype)}</span></div>`).join("")}</div></div>` : ""}
      <div class="map-step"><div class="map-k">Answer</div><div class="map-v">
        ${a.state ? `<div class="row">${lamp(a.state)}<b class="code-cell st-${a.state}">${esc(a.code || "")}</b><span class="faint small">${a.ms != null ? `${a.ms} ms` : ""}</span><span class="spacer"></span><a class="small" href="#/binding?path=${encodeURIComponent(d.path)}">Health history</a></div>` : '<span class="faint small">not probed yet</span>'}
        ${a.request ? `<div class="req" style="margin-top:4px" title="${esc(a.request)}">${esc(readableRequest(a.request))}</div>` : ""}</div></div>
    </div>`;
  };
  /* manual mapping: pick the source, keep its rule or type the address, test it, save it */
  const openEdit = () => {
    const d = ui.leaf, m = ui.map;
    if (!d || !m) return;
    if (!m.sources.length) { toast("No source is enabled: add one in Adapters", true); return; }
    const ov = d.manual || {};
    ui.editing = { source_id: ov.source_id || d.source_id || m.sources[0].id, mode: ov.address ? "address" : "rule",
      address: ov.address || d.address || {}, result: null };
    drawEdit();
  };
  const closeEdit = () => { ui.editing = null; el("m-edit-box").innerHTML = ""; const b = document.getElementById("m-edit"); if (b) b.hidden = false; };
  const editAddress = () => {
    const e = ui.editing, src = ui.map.sources.find((x) => x.id === e.source_id);
    const out = {};
    (src ? src.address_fields : []).forEach((f) => { const i = document.querySelector(`#me-addr [data-k="${f.key}"]`); if (i) out[f.key] = i.value.trim(); });
    return out;
  };
  const drawEdit = () => {
    const e = ui.editing, box = document.getElementById("m-edit-box");
    if (!e || !box) return;
    const d = ui.leaf, src = ui.map.sources.find((x) => x.id === e.source_id) || ui.map.sources[0];
    const res = e.result;
    box.innerHTML = `<div class="map-edit">
      <div class="row wrap" style="gap:8px"><b>Edit mapping</b><span class="faint small">${esc(tail(d.path, 3))}</span></div>
      <label class="field"><span>Source <span class="faint">${esc(src.type_label || src.type)}</span></span><select id="me-src">${ui.map.sources.map((x) => `<option value="${esc(x.id)}" ${x.id === src.id ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select></label>
      <div class="seg" id="me-mode"><button data-m="rule" class="${e.mode === "rule" ? "on" : ""}">Use the source's rule</button><button data-m="address" class="${e.mode === "address" ? "on" : ""}">Type the point</button></div>
      ${e.mode === "rule"
        ? `<div class="small muted">AISEAM keeps applying ${esc(src.name)}'s rule to this leaf (${src.rule.length ? src.rule.map((r) => esc(r.label)).join(", ") : "the source resolves the point itself"}). Use this to move a leaf to another source.</div>`
        : `<div id="me-addr" class="me-addr">${src.address_fields.map((f) => `<label class="field"><span>${esc(f.label)} <span class="faint mono">${esc(f.key)}</span></span><input class="mono" data-k="${esc(f.key)}" value="${esc(e.address[f.key] != null ? String(e.address[f.key]) : "")}" spellcheck="false" autocomplete="off"></label>`).join("")}
           <button class="btn btn-sm" id="me-propose" title="Fill the fields with what the source's rule finds for this leaf">Fill from the rule</button></div>`}
      ${res ? `<div class="me-result">${res.error ? `<div class="msg err"><span class="ico">!</span>${esc(res.error)}</div>` : `
        <div class="row">${lamp(res.state === "unbound" ? "unbound" : res.state)}<b class="code-cell st-${res.state}">${esc(res.code || "")}</b><span class="faint small">${res.ms != null ? `${res.ms} ms` : ""}</span>${res.proposed ? '<span class="badge">from the rule</span>' : ""}</div>
        ${res.point ? `<div class="mono small" style="margin-top:3px">${esc(res.point.label)}</div>` : ""}
        ${res.value ? `<div class="small">Last value <b class="mono">${leafValue({ value: res.value, unit: res.unit })}</b> <span class="faint">${res.last_ts ? ago(res.last_ts) : ""}</span></div>` : ""}
        ${res.detail ? `<div class="small muted">${esc(res.detail)}</div>` : ""}`}</div>` : ""}
      <div class="row wrap" style="gap:6px"><button class="btn btn-sm" id="me-test">Test</button><button class="btn btn-sm btn-primary" id="me-save">Save as manual mapping</button>
        ${d.manual ? '<button class="btn btn-sm" id="me-revert" title="Remove the manual mapping: the leaf is bound by the rules again">Revert to automatic</button>' : ""}
        <span class="spacer"></span><button class="btn btn-sm btn-ghost" id="me-cancel">Cancel</button></div>
    </div>`;
    el("me-src").onchange = (ev) => { e.source_id = ev.target.value; e.address = {}; e.result = null; drawEdit(); };
    el("me-mode").onclick = (ev) => { const b = ev.target.closest("[data-m]"); if (!b) return; if (e.mode === "address") e.address = editAddress(); e.mode = b.dataset.m; e.result = null; drawEdit(); };
    el("me-cancel").onclick = closeEdit;
    const propose = document.getElementById("me-propose");
    if (propose) propose.onclick = async () => {
      const r = await test(null);
      if (r && r.address) { e.address = r.address; drawEdit(); }
    };
    el("me-test").onclick = () => test(e.mode === "address" ? editAddress() : null);
    el("me-save").onclick = save;
    const rv = document.getElementById("me-revert");
    if (rv) rv.onclick = revert;
  };
  const test = async (address) => {
    const e = ui.editing;
    try { e.result = await api("binding/map/test", { method: "POST", body: { path: ui.sel, source_id: e.source_id, address } }); }
    catch (err) { e.result = { error: err.message }; }
    if (e.mode === "address" && address) e.address = address;
    drawEdit();
    return e.result;
  };
  const save = async () => {
    const e = ui.editing;
    const address = e.mode === "address" ? editAddress() : null;
    if (address) e.address = address;
    try {
      el("me-save").disabled = true;
      await api("binding/overrides", { method: "PUT", body: { path: ui.sel, source_id: e.source_id, address } });
      toast("Manual mapping saved: the leaf is bound again");
      closeEdit(); await load(); drawLeaf();
    } catch (err) { e.result = { error: err.message }; drawEdit(); }
  };
  const revert = async () => {
    try {
      await api(`binding/overrides?path=${encodeURIComponent(ui.sel)}`, { method: "DELETE" });
      toast("Manual mapping removed: the leaf is bound by the rules again");
      closeEdit(); await load(); drawLeaf();
    } catch (err) { toast(err.message, true); }
  };
  el("m-edit").onclick = openEdit;
  const load = async () => {
    try { ui.map = await api("binding/map"); } catch (e) { el("m-groups").innerHTML = `<div class="card card-body"><div class="msg err"><span class="ico">!</span>${esc(e.message)}</div></div>`; return; }
    draw();
  };
  el("m-src").onclick = (e) => { const b = e.target.closest("[data-src]"); if (!b) return; ui.source = b.dataset.src; draw(); };
  el("m-q").oninput = (e) => { ui.q = e.target.value; draw(); };
  el("m-groups").onclick = (e) => {
    const tr = e.target.closest("tr[data-path]"); if (!tr) return;
    if (ui.sel !== tr.dataset.path) closeEdit();
    ui.sel = tr.dataset.path; draw(); drawLeaf();
    history.replaceState(null, "", `#/binding/mapping?path=${encodeURIComponent(ui.sel)}`);
    if (window.innerWidth < 1100) document.querySelector(".map-side")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  await load();
  drawLeaf();
  every(8000, async () => { await load(); });
}
function readableRequest(r) {
  // the probe's request line, with the query string decoded so an InfluxQL or HDM query reads as text
  try { return decodeURIComponent(String(r).replace(/\+/g, " ")); } catch { return r; }
}
function bindingTabs(on) {
  return `<div class="tabs page-tabs" role="tablist"><a role="tab" href="#/binding" class="${on === "health" ? "on" : ""}">Health</a><a role="tab" href="#/binding/mapping" class="${on === "mapping" ? "on" : ""}">Mapping</a></div>`;
}
async function pageBinding(parts, params) {
  if (parts[0] === "mapping") return pageMapping(params);
  app.innerHTML = `
  <div class="page-head"><div><h1>Binding</h1>
    <div class="sub">For every leaf the context declares, AISEAM asks the bound source for its last value and records the source's own answer. A green lamp means the context and the source agree on that signal.</div></div>
    <div class="actions"><button class="btn" id="b-rebind" title="Bind the context to the sources again now, for example after fixing a source">Re-bind</button>
      <button class="btn btn-primary" id="b-probe">Probe now</button></div></div>
  ${bindingTabs("health")}
  <div class="readouts" id="b-read"></div>
  <div class="split-r" style="margin-top:8px">
    <div class="stack">
      <div class="card"><div class="card-head"><h2>Annunciator</h2><span class="small faint">one window per asset, one lamp per signal; select a lamp for details</span></div><div id="b-annun"><div class="empty">Waiting for the first probe</div></div></div>
      <div class="card"><div class="card-head"><h2>Leaves</h2>
        <div class="row"><div class="chips" id="b-states"></div><select id="b-src" style="width:170px"></select>
          <div class="search" style="width:190px">${ICON.search}<input id="b-q" placeholder="Filter by path or answer"></div></div></div>
        <div class="table-wrap" style="max-height:460px" id="b-table"></div></div>
    </div>
    <div class="stack">
      <div class="card"><div class="card-head"><h2>Selected leaf</h2></div><div id="b-detail"><div class="empty">No leaf selected</div></div></div>
      <div class="card"><div class="card-head"><h2>Sources</h2></div><div class="table-wrap" id="b-sources"></div></div>
      <div class="card"><div class="card-head"><h2>Simulated faults</h2><span class="small faint">PoC only</span></div><div id="b-faults"></div></div>
      <div class="card"><div class="card-head"><h2>Probe settings</h2></div><div class="card-body" id="b-settings"></div></div>
    </div>
  </div>`;
  const ui = { sel: params.path || null, state: params.state || "", source: params.source || "", q: "", rep: null, settingsDrawn: false };
  const draw = () => {
    const r = ui.rep; if (!r) return;
    const s = r.summary, lr = r.last_run;
    const ro = [
      ["Leaves declared", s.leaves, "by the context", ""],
      ["Answering", `${s.aligned}/${s.leaves}`, s.aligned_pct != null ? `${s.aligned_pct}% aligned` : "", worstState(s)],
      ["Errors", s.error, "source call failed", s.error ? "error" : "ok"],
      ["Not bound", s.unbound, "no source has the signal", s.unbound ? "unbound" : "ok"],
      ["No values", s.empty, "answered, but empty", s.empty ? "empty" : "ok"],
      ["Stale", s.stale, `older than ${Math.round(r.settings.stale_after_s / 60)} min`, s.stale ? "stale" : "ok"],
      ["Last check", lr ? hm(lr.at) : "—", lr ? `${lr.probed} probed in ${lr.seconds} s${r.running ? ", running" : ""}` : (r.running ? "running" : "not yet"), ""],
    ];
    el("b-read").innerHTML = ro.map(([l, v, h, st]) =>
      `<div class="tile"><div class="label">${l}</div><div class="value">${st ? lamp(st) : ""}${esc(v)}</div><div class="hint">${esc(h)}</div></div>`).join("");
    // annunciator: one window per asset
    const groups = {};
    r.rows.forEach((x) => { const a = x.path.split("/").slice(0, -1).join("/"); (groups[a] = groups[a] || []).push(x); });
    const order = Object.keys(groups).sort();
    el("b-annun").innerHTML = order.length ? `<div class="annun">${order.map((a) => {
      const rows = groups[a].sort((x, y) => x.path.localeCompare(y.path));
      const alarm = rows.some((x) => x.state === "error" || x.state === "unbound");
      return `<div class="annun-tile ${alarm ? "alarm" : ""}"><div class="t"><b>${esc(short(a))}</b><span>${esc(tail(a, 3).split("/").slice(0, 2).join(" / "))}</span></div>
        ${rows.map((x) => `<button class="annun-sig st-${x.state} ${ui.sel === x.path ? "sel" : ""}" data-path="${esc(x.path)}">${lamp(x.state, x.state === "error" || x.state === "unbound" ? "blink" : "")}<span>${esc(short(x.path))}</span><span class="c">${esc(x.state === "ok" ? (x.code || "") : x.code || STATE_LABEL[x.state])}</span></button>`).join("")}</div>`;
    }).join("")}</div>` : '<div class="empty">No leaves in the context</div>';
    // filters
    const chips = [["", "All", s.leaves], ["ok", "Answering", s.ok], ["stale", "Stale", s.stale], ["empty", "No values", s.empty], ["error", "Error", s.error], ["unbound", "Not bound", s.unbound]];
    el("b-states").innerHTML = chips.map(([k, l, n]) => `<button class="chip ${ui.state === k ? "on" : ""}" data-st="${k}">${k ? lamp(k) : ""}${l}<span class="n">${n}</span></button>`).join("");
    const srcSel = document.getElementById("b-src");
    if (!srcSel) return;   // the page was left while loading
    const srcs = r.sources.map((x) => x.source);
    if (srcSel.dataset.k !== srcs.join("|")) {
      srcSel.innerHTML = `<option value="">All sources</option>` + srcs.map((x) => `<option>${esc(x)}</option>`).join("");
      srcSel.dataset.k = srcs.join("|"); srcSel.value = ui.source;
    }
    const q = ui.q.toLowerCase();
    const rows = r.rows.filter((x) => (!ui.state || x.state === ui.state) && (!ui.source || x.source === ui.source)
      && (!q || x.path.toLowerCase().includes(q) || String(x.code || "").toLowerCase().includes(q)));
    el("b-table").innerHTML = rows.length ? `<table><thead><tr><th></th><th>Leaf</th><th>Source</th><th>Answer</th><th class="num">ms</th><th class="num">Last value</th><th>Value age</th><th>Checked</th></tr></thead><tbody>
      ${rows.map((x) => `<tr class="clickable ${ui.sel === x.path ? "sel" : ""}" data-path="${esc(x.path)}"><td style="width:18px">${lamp(x.state)}</td>
        <td class="mono small">${esc(tail(x.path, 4))}</td><td>${esc(x.source || "—")}</td><td class="code-cell st-${x.state}">${esc(x.code || "")}</td>
        <td class="num">${x.ms != null ? num(x.ms) : "—"}</td><td class="num">${leafValue(x)}</td><td class="small">${ageText(x)}</td><td class="small faint">${x.at ? hm(x.at) : "—"}</td></tr>`).join("")}
      </tbody></table>` : '<div class="empty">No leaves match the filter</div>';
    el("b-sources").innerHTML = r.sources.length ? `<table><thead><tr><th>Source</th><th class="num">Leaves</th><th class="num">OK</th><th class="num">Err</th><th class="num">Unb.</th><th class="num">p50 ms</th></tr></thead><tbody>
      ${r.sources.map((x) => `<tr><td>${lamp(x.error || x.unbound ? "error" : x.stale || x.empty ? "stale" : "ok")} ${esc(x.source)} <span class="faint small">${esc(x.type || "")}</span></td>
        <td class="num">${x.leaves}</td><td class="num">${x.ok + x.stale}</td><td class="num">${x.error}</td><td class="num">${x.unbound}</td><td class="num">${x.p50_ms != null ? num(x.p50_ms) : "—"}</td></tr>`).join("")}</tbody></table>` : '<div class="empty">No sources</div>';
    if (!ui.settingsDrawn) {
      ui.settingsDrawn = true;
      const st = r.settings;
      el("b-settings").innerHTML = `<div class="form-grid">
        <label class="field"><span>Probe every (s)</span><input id="h-int" type="number" min="5" value="${st.interval_s}"></label>
        <label class="field"><span>Timeout (s)</span><input id="h-to" type="number" min="1" value="${st.timeout_s}"></label>
        <label class="field"><span>Stale after (min)</span><input id="h-st" type="number" min="1" value="${Math.round(st.stale_after_s / 60)}"></label>
        <div class="field" style="align-self:end"><button class="btn" id="h-save">Save settings</button></div></div>
        <div class="small faint" style="margin-top:4px">Each probe asks for one last value per leaf. The probe also runs at once when the context or the adapters change.</div>`;
      el("h-save").onclick = async () => {
        await api("binding/health/settings", { method: "PUT", body: { interval_s: +document.getElementById("h-int").value, timeout_s: +document.getElementById("h-to").value, stale_after_s: 60 * +document.getElementById("h-st").value } });
        toast("Probe settings saved");
      };
    }
  };
  const drawDetail = async () => {
    const box = document.getElementById("b-detail");
    if (!box) return;   // the page was left while loading
    if (!ui.sel) { box.innerHTML = '<div class="empty">No leaf selected</div>'; return; }
    let d;
    try { d = await api(`binding/health/leaf?path=${encodeURIComponent(ui.sel)}`); }
    catch (e) { box.innerHTML = `<div class="card-body"><div class="msg warn"><span class="ico">!</span>${esc(e.message)}</div></div>`; return; }
    const r = d.row;
    box.innerHTML = `<div class="card-body">
      <div class="row">${lamp(r.state, "lg")}<b>${esc(STATE_LABEL[r.state])}</b><span class="code-cell st-${r.state}">${esc(r.code || "")}</span><span class="spacer"></span>
        <button class="btn btn-sm" id="d-probe">Probe this leaf</button><a class="btn btn-sm" href="#/context?path=${encodeURIComponent(r.path)}">Open in context</a></div>
      ${r.detail ? `<div class="msg ${r.state === "error" || r.state === "unbound" ? "err" : "warn"}" style="margin-top:6px"><span class="ico">!</span><span>${esc(r.detail)}</span></div>` : ""}
      <dl class="kv" style="margin-top:6px">
        <dt>Leaf</dt><dd class="mono small">${esc(r.path)}</dd>
        <dt>Declared by</dt><dd>${esc(r.context || "—")}</dd>
        <dt>Bound to</dt><dd>${esc(r.source || "—")} <span class="faint">${esc(r.source_type || "")}</span></dd>
        <dt>Native address</dt><dd class="mono small">${r.address ? esc(JSON.stringify(r.address)) : "—"}</dd>
        ${r.request ? `<dt>Request</dt><dd class="req">${esc(r.request)}</dd>` : ""}
        <dt>Latency</dt><dd class="mono small">${r.ms != null ? num(r.ms) + " ms" : "—"}</dd>
        <dt>Last value</dt><dd class="mono small">${leafValue(r)}${r.last_ts ? ` <span class="faint">at ${dt(r.last_ts)}</span>` : ""}</dd>
      </dl></div>
      <div class="table-wrap" style="max-height:200px;border-top:1px solid var(--rule)"><table><thead><tr><th>Checked</th><th></th><th>Answer</th><th class="num">ms</th></tr></thead><tbody>
        ${d.history.map((h) => `<tr><td class="small mono">${hm(h.at)}</td><td style="width:18px">${lamp(h.state)}</td><td class="code-cell st-${h.state}">${esc(h.code || "")}</td><td class="num">${h.ms != null ? num(h.ms) : "—"}</td></tr>`).join("")}
      </tbody></table></div>`;
    el("d-probe").onclick = async () => {
      await api("binding/health/probe", { method: "POST", body: { paths: [ui.sel] } });
      await load(); drawDetail();
    };
  };
  const load = async () => { ui.rep = await api("binding/health"); draw(); };
  const loadFaults = async () => {
    const box = document.getElementById("b-faults");
    if (!box) return;   // the page was left while loading
    try {
      const f = await api("sim/faults");
      // each fault is simulated by one simulator: it can be switched on only while an adapter of that type is in use
      box.innerHTML = `<div class="adapter-list">${f.map((x) => `<div class="adapter ${x.available === false && !x.active ? "off" : ""}"><label class="switch"><input type="checkbox" data-fault="${x.id}" ${x.active ? "checked" : ""} ${x.available === false && !x.active ? "disabled" : ""}><i></i></label>
        <div class="grow"><b>${esc(x.label || x.id)}</b><div class="small muted" style="white-space:normal">${esc(x.description)}</div>
        ${x.available === false ? `<div class="small faint" style="white-space:normal">Needs ${esc(x.needs || "its simulator")}: not in use</div>` : ""}</div></div>`).join("")}</div>
        <div class="card-body" style="padding-top:4px"><button class="btn btn-sm" id="f-clear">Clear all faults</button></div>`;
      box.onchange = async (e) => {
        const t = e.target.closest("[data-fault]"); if (!t) return;
        await api("sim/faults", { method: "POST", body: { [t.dataset.fault]: t.checked } });
        toast(t.checked ? `Fault injected: AISEAM re-binds and probes in a few seconds` : `Fault cleared`);
        setTimeout(async () => { await api("binding/health/probe", { method: "POST", body: {} }); load(); drawDetail(); }, 2500);
      };
      el("f-clear").onclick = async () => {
        await api("sim/faults", { method: "POST", body: { reset: true } }); toast("All faults cleared"); loadFaults();
        setTimeout(async () => { await api("binding/health/probe", { method: "POST", body: {} }); load(); drawDetail(); }, 2500);
      };
    } catch (e) { box.innerHTML = `<div class="card-body faint small">${esc(e.message)}</div>`; }
  };
  app.onclick = (e) => {
    const sig = e.target.closest("[data-path]");
    if (sig && (sig.classList.contains("annun-sig") || sig.tagName === "TR")) { ui.sel = sig.dataset.path; draw(); drawDetail(); return; }
    const ch = e.target.closest("[data-st]");
    if (ch) { ui.state = ch.dataset.st; draw(); }
  };
  el("b-src").onchange = (e) => { ui.source = e.target.value; draw(); };
  el("b-q").oninput = (e) => { ui.q = e.target.value; draw(); };
  el("b-probe").onclick = async (e) => {
    e.target.disabled = true;
    try { ui.rep = await api("binding/health/probe", { method: "POST", body: {} }); draw(); drawDetail(); toast(`Probed ${ui.rep.last_run.probed} leaves in ${ui.rep.last_run.seconds} s`); }
    catch (err) { toast(err.message, true); }
    e.target.disabled = false;
  };
  el("b-rebind").onclick = async () => {
    try { ui.rep = await api("binding/health/probe", { method: "POST", body: { rebind: true } }); draw(); toast("Binding refreshed and probed"); }
    catch (err) { toast(err.message, true); }
  };
  await load();
  drawDetail();
  loadFaults();
  every(4000, async () => { await load(); if (ui.sel) drawDetail(); });
  every(6000, loadFaults);
}

/* ================================================================== AGGREGATIONS */
async function loadFunctions() { S.functions = (await api("functions")).functions; return S.functions; }

async function pageAggregations(parts, params) {
  if (parts[0]) return pageAggregationDetail(parts[0]);
  await loadFunctions();
  const tab = params.tab || "list";
  app.innerHTML = `
  <div class="page-head"><div><h1>Aggregations</h1><div class="sub">Definitions stored as data: AISEAM rebuilds their history and keeps them up to date by itself, whatever adapters are plugged in.</div></div>
    <div class="actions"><button class="btn btn-primary" id="new">${ICON.plus} Aggregation</button></div></div>
  <div class="tabs"><button class="${tab === "list" ? "on" : ""}" data-t="list">Definitions</button><button class="${tab === "fn" ? "on" : ""}" data-t="fn">Available functions</button></div>
  <div id="tab"></div>`;
  document.querySelector(".tabs").onclick = (e) => { const b = e.target.closest("button"); if (b) location.hash = `#/aggregations?tab=${b.dataset.t}`; };
  el("new").onclick = () => openEditor(null, {});
  if (params.new) openEditor(null, { select: params.select });
  const box = document.getElementById("tab");
  if (tab === "fn") return renderFunctions(box);
  box.innerHTML = `<div class="card"><div class="card-head"><div class="search" style="width:340px">${ICON.search}<input id="filter" placeholder="Filter by name, function, selector…"></div><span class="faint small" id="count"></span></div><div class="table-wrap" id="list"></div></div>`;
  let rows = [];
  const render = () => {
    const q = document.getElementById("filter").value.toLowerCase();
    const shown = rows.filter((a) => !q || JSON.stringify(a.definition).toLowerCase().includes(q));
    setText("count", `${shown.length} of ${rows.length}`);
    el("list").innerHTML = `<table><thead><tr><th>Name</th><th>Computation</th><th>Window</th><th>Group by</th><th>Status</th><th>Owner</th><th class="num">Results</th><th>Last run</th><th></th></tr></thead><tbody>
    ${shown.map((a) => { const d = a.definition; return `<tr class="clickable" data-name="${esc(a.name)}">
      <td><div style="font-weight:600">${esc(d.title || a.name)}</div><div class="mono small faint">${esc(a.name)} · v${a.version}</div></td>
      <td>${d.type === "derived" ? `<span class="badge violet">derived</span> <span class="mono small">${esc(d.expression)}</span>` : `<span class="badge primary">${esc(d.function)}</span> <span class="mono small muted">${esc(tail(d.select || "", 4))}</span>`}</td>
      <td>${d.type === "derived" ? '<span class="faint">as inputs</span>' : esc(windowText(d.window))}</td><td>${d.type === "derived" ? '<span class="faint">as inputs</span>' : esc(d.group_by || "—")}</td><td>${statusBadge(a.status)}</td><td>${ownerBadge(a.owner)}</td>
      <td class="num">${num(a.results)}</td><td class="muted small">${ago(a.last_run)}</td>
      <td style="white-space:nowrap"><button class="icon-btn" data-edit="${esc(a.name)}" title="Edit">${ICON.edit}</button><button class="icon-btn" data-del="${esc(a.name)}" title="Delete">${ICON.trash}</button></td></tr>`; }).join("")}
    </tbody></table>`;
  };
  every(5000, async () => { rows = await api("aggregations"); if (document.getElementById("list")) render(); });
  el("filter").oninput = render;
  el("list").onclick = async (e) => {
    const ed = e.target.closest("[data-edit]"), del = e.target.closest("[data-del]");
    if (ed) { e.stopPropagation(); const a = rows.find((r) => r.name === ed.dataset.edit); return openEditor(a.name, a.definition); }
    if (del) { e.stopPropagation(); return deleteAgg(del.dataset.del); }
    const tr = e.target.closest("tr[data-name]");
    if (tr) location.hash = `#/aggregations/${encodeURIComponent(tr.dataset.name)}`;
  };
}
async function deleteAgg(name) {
  if (!confirm(`Delete the aggregation "${name}"? Its REST route and MCP tool disappear too.`)) return false;
  try { await api(`aggregations/${name}`, { method: "DELETE" }); toast(`Deleted ${name}`); return true; }
  catch (e) { toast(e.message, true); return false; }
}
function renderFunctions(box) {
  const fns = S.functions;
  box.innerHTML = `<div class="card"><div class="card-head"><div><h2>Function catalogue</h2><div class="small muted">Plugin functions live in <span class="mono">aiseam/plugins/*.py</span>: add a file and reload, without restarting.</div></div>
    <button class="btn" id="reload">${ICON.refresh} Reload plugins</button></div>
    <div class="table-wrap"><table><thead><tr><th>Function</th><th>Applies to</th><th>Description</th><th>Parameters</th><th>Requirements</th><th>Origin</th></tr></thead><tbody>
    ${fns.map((f) => `<tr><td><div style="font-weight:600">${esc(f.label)}</div><div class="mono small faint">${esc(f.name)}</div></td>
      <td>${f.source === "num" ? "numeric series" : "state series"}</td><td class="muted">${esc(f.description)}</td>
      <td class="mono small">${Object.keys(f.params).map(esc).join(", ") || "—"}</td>
      <td>${f.requires_semantics ? `<span class="badge warn">${esc(f.requires_semantics)} semantics</span>` : "—"}</td>
      <td>${f.plugin ? `<span class="badge violet">plugin · ${esc(f.plugin)}</span>` : '<span class="badge">built-in</span>'}</td></tr>`).join("")}
    </tbody></table></div></div>`;
  el("reload").onclick = async () => {
    const r = await api("functions/reload", { method: "POST" });
    toast(`Plugins reloaded: ${r.loaded.join(", ") || "none"}${r.errors.length ? " — errors: " + r.errors.join("; ") : ""}`, r.errors.length);
    await loadFunctions(); renderFunctions(box);
  };
}

async function pageAggregationDetail(name) {
  const a = await api(`aggregations/${encodeURIComponent(name)}`);
  const d = a.definition, p = a.plan;
  app.innerHTML = `
  <div class="page-head"><div><div class="small muted"><a href="#/aggregations">Aggregations</a> / ${esc(name)}</div>
      <div class="row wrap" style="margin-top:4px"><h1>${esc(d.title || name)}</h1><span class="badge ${d.type === "derived" ? "violet" : "primary"}">${d.type === "derived" ? "derived" : "metric"}</span>
      <span id="st">${statusBadge(a.status)}</span>${ownerBadge(a.owner)}<span class="badge">v${a.version}</span></div>
      ${d.description ? `<div class="sub">${esc(d.description)}</div>` : ""}</div>
    <div class="actions"><a class="btn" href="#/alarms/rules?new=1&aggregation=${encodeURIComponent(name)}">Alarm on this aggregation</a><button class="btn" id="edit">${ICON.edit} Edit</button><button class="btn" id="rec">${ICON.refresh} Recompute history</button><button class="btn btn-danger" id="del">${ICON.trash} Delete</button></div></div>
  <div class="grid cols-3">
    <div class="card card-body"><h3>Definition</h3><dl class="kv">
      ${d.type === "derived" ? `<dt>Formula</dt><dd class="mono">${esc(d.expression)}</dd><dt>Inputs</dt><dd>${Object.entries(d.inputs).map(([k, v]) => `<span class="mono">${esc(k)}</span> = <a href="#/aggregations/${esc(v)}">${esc(v)}</a>`).join("<br>")}</dd>`
      : `<dt>Selector</dt><dd class="mono small">${esc(d.select)}</dd>${d.field ? `<dt>Field</dt><dd class="mono">${esc(d.field)}</dd>` : ""}<dt>Function</dt><dd><span class="badge primary">${esc(d.function)}</span> ${Object.keys(d.params || {}).length ? `<span class="mono small">${esc(JSON.stringify(d.params))}</span>` : ""}</dd>`}
      <dt>Window</dt><dd>${esc(p.window_text || windowText(d.window))}</dd><dt>Group by</dt><dd>${esc(p.group_by || d.group_by)}</dd>
      <dt>History</dt><dd>${esc(d.backfill)}</dd><dt>Refresh every</dt><dd>${d.refresh_s} s</dd><dt>Unit</dt><dd>${esc(p.unit || "—")}</dd>
      ${p.series_count != null ? `<dt>Series</dt><dd>${p.series_count}</dd>` : ""}</dl></div>
    <div class="card card-body"><h3>Where to find it</h3>
      <p class="small muted">REST route generated for this aggregation</p>${copyLine(`${location.origin}${a.endpoints.rest}?last=5`, `${a.endpoints.rest}?last=5`)}
      <p class="small muted" style="margin-top:6px">Generated MCP tool</p>${copyLine(a.endpoints.mcp_tool)}
      <p class="small muted" style="margin-top:6px">MCP resource</p>${copyLine(`aiseam://aggregations/${name}`)}</div>
    <div class="card card-body"><h3>Execution</h3><dl class="kv" id="exec"></dl>
      ${p.warnings && p.warnings.length ? p.warnings.map((w) => `<div class="msg warn" style="margin-top:8px"><span class="ico">!</span>${esc(w)}</div>`).join("") : ""}
      ${a.last_error ? `<div class="msg err" style="margin-top:8px"><span class="ico">!</span>${esc(a.last_error)}</div>` : ""}</div>
  </div>
  <div class="card" style="margin-top:8px"><div class="card-head"><h2>Results</h2><div class="seg" id="lastn">${[["12", "last 12"], ["48", "last 48"], ["", "whole history"]].map(([v, l], i) => `<button data-n="${v}" class="${i === 0 ? "on" : ""}">${l}</button>`).join("")}</div></div>
    <div class="card-body"><div id="res-chart" style="min-height:280px"></div></div>
    <div class="divider" style="margin:0"></div><div class="table-wrap" style="max-height:360px" id="res-table"></div></div>
  <div class="grid cols-2" style="margin-top:8px">
    <div class="card"><div class="card-head"><h2>Definition (JSON)</h2><button class="icon-btn" data-copy='${esc(JSON.stringify(d))}' title="Copy">${ICON.copy}</button></div><div class="card-body"><pre class="code">${esc(JSON.stringify(d, null, 2))}</pre></div></div>
    <div class="card"><div class="card-head"><h2>Versions</h2></div><div class="table-wrap"><table><thead><tr><th>Version</th><th>Created</th><th>Changes</th></tr></thead><tbody>
      ${a.versions.map((v, i) => { const prev = a.versions[i + 1]; const diff = prev ? Object.keys(v.definition).filter((k) => JSON.stringify(v.definition[k]) !== JSON.stringify(prev.definition[k])) : ["first version"];
        return `<tr><td>v${v.version}${v.version === a.version ? ' <span class="badge good">current</span>' : ""}</td><td class="muted small">${dt(v.created_at)}</td><td class="mono small">${esc(diff.join(", "))}</td></tr>`; }).join("")}
    </tbody></table></div></div>
  </div>`;
  el("edit").onclick = () => openEditor(name, d);
  el("rec").onclick = async () => { const r = await api(`aggregations/${name}/recompute`, { method: "POST" }); toast(`Recomputation started (job ${r.job})`); };
  el("del").onclick = async () => { if (await deleteAgg(name)) location.hash = "#/aggregations"; };
  let lastN = "12";
  el("lastn").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; document.querySelectorAll("#lastn button").forEach((x) => x.classList.toggle("on", x === b)); lastN = b.dataset.n; load(); };
  const load = async () => {
    const r = await api(`aggregations/${name}/results${lastN ? `?last=${lastN}` : ""}`);
    el("st").innerHTML = statusBadge(r.status);
    el("exec").innerHTML = `<dt>Last run</dt><dd>${ago(r.last_run)}</dd><dt>Results shown</dt><dd>${num(r.count)}</dd><dt>Open windows</dt><dd>${r.results.filter((x) => !x.complete).length} (still updating)</dd>`;
    renderResults(r, d, p);
  };
  every(10000, load);
}
function renderResults(r, d, p) {
  const rows = r.results;
  const groups = [...new Set(rows.map((x) => x.grp))].sort();
  const label = groupLabeler(groups);
  const box = document.getElementById("res-chart");
  if (!box) return;   // the page was left while loading
  const wtype = (d.window || p.window || {}).type;
  if (wtype === "fixed" || wtype === "rolling") {
    const labels = {};
    rows.forEach((x) => (labels[x.window_start] = x.label));
    Charts.line(box, { series: groups.slice(0, 8).map((g) => ({ name: label(g), points: rows.filter((x) => x.grp === g).map((x) => [x.window_start, x.value]) })), unit: r.unit, height: 280, labels });
  } else {
    const labs = [...new Set(rows.map((x) => x.label))];
    Charts.bars(box, { labels: labs, series: groups.slice(0, 8).map((g) => ({ name: label(g), values: labs.map((l) => (rows.find((x) => x.grp === g && x.label === l) || {}).value ?? null) })), unit: r.unit, height: 280 });
  }
  if (groups.length > 8) box.insertAdjacentHTML("beforeend", `<div class="small muted" style="margin-top:6px">The chart shows 8 of ${groups.length} groups (one colour per group): every value is in the table below.</div>`);
  const sorted = [...rows].sort((a, b) => b.window_start - a.window_start || a.grp.localeCompare(b.grp)).slice(0, 200);
  el("res-table").innerHTML = `<table><thead><tr><th>Window</th><th>Group</th><th class="num">Value${r.unit ? ` (${esc(r.unit)})` : ""}</th><th class="num">Samples</th><th>State</th></tr></thead><tbody>
    ${sorted.map((x) => `<tr><td>${esc(x.label)}</td><td class="mono small">${esc(x.grp === "*" ? "total" : tail(x.grp, 2))}</td><td class="num">${num(x.value)}</td><td class="num muted">${num(x.samples)}</td><td>${x.complete ? '<span class="badge">closed</span>' : '<span class="badge primary">open</span>'}</td></tr>`).join("")}
  </tbody></table>`;
}

/* ------------------------------------------------------------------ editor */
const DEFAULT_SHIFTS = [{ name: "morning", start: "06:00", end: "14:00" }, { name: "afternoon", start: "14:00", end: "22:00" }, { name: "night", start: "22:00", end: "06:00" }];
/* examples for the editor, the API and the MCP pages, taken from the live context: whatever context
   provider and sources are plugged in, the samples point at signals that exist right now */
const SAMPLES = { leaf: "", other: "", name: "", selector: "", selectors: [], group: "", browse: "", level: "", state: null, stateSelector: "", agg: "" };
async function loadSamples() {
  try {
    const [b, sc, aggs] = await Promise.all([api("context/binding"), api("context/schema"), api("aggregations").catch(() => [])]);
    const leaves = [...new Map((b.series || []).map((x) => [x.node_path || x.path, x])).values()];
    const paths = leaves.map((x) => x.node_path || x.path);
    if (!paths.length) return SAMPLES;
    const nameOf = (q) => q.split("/").pop();
    const count = {};
    paths.forEach((q) => { count[nameOf(q)] = (count[nameOf(q)] || 0) + 1; });
    // a selector for a leaf name: '+' wherever the paths of that name differ
    const selectorFor = (name) => {
      const ps = paths.filter((q) => nameOf(q) === name).map((q) => q.split("/"));
      if (!ps.length) return "";
      return ps[0].map((seg, i) => (ps.every((q) => q.length === ps[0].length && q[i] === seg) ? seg : "+")).join("/");
    };
    const byCount = Object.keys(count).sort((x, y) => count[y] - count[x] || x.localeCompare(y));
    // the most common measurement name (e.g. temperature on every asset) makes the most telling selector
    const measNames = byCount.filter((nm) => leaves.some((x) => x.kind === "measurement" && x.dtype !== "category" && nameOf(x.node_path || x.path) === nm));
    const meas = leaves.find((x) => x.kind === "measurement" && nameOf(x.node_path || x.path) === measNames[0]) || leaves[0];
    const leaf = meas.node_path || meas.path, segs = leaf.split("/");
    const levels = sc.levels || [];
    Object.assign(SAMPLES, {
      leaf, name: nameOf(leaf), selector: selectorFor(nameOf(leaf)), selectors: byCount.slice(0, 8).map(selectorFor),
      other: paths.find((q) => nameOf(q) !== nameOf(leaf)) || leaf,
      group: segs.slice(0, Math.max(1, Math.min(segs.length - 1, levels.length - 2))).join("/"),
      browse: segs.slice(0, Math.max(1, Math.min(segs.length - 1, levels.length - 3))).join("/"),
      level: levels.length >= 3 ? levels[levels.length - 3] : levels[0] || "",
      agg: (aggs[0] && aggs[0].name) || "",
    });
    const st = leaves.find((x) => x.kind === "state" && x.dtype === "category");
    SAMPLES.state = null;
    if (st) {
      SAMPLES.stateSelector = selectorFor(nameOf(st.node_path || st.path));
      try {
        const t = await api(`context/tree?path=${encodeURIComponent(st.node_path || st.path)}&depth=1`);
        const cats = ((t.fields || [])[0] || {}).categories || [];
        SAMPLES.state = cats.length ? cats[cats.length - 1] : null;
      } catch { /* no categories: the samples use a numeric function instead */ }
    }
  } catch { /* keep the previous samples */ }
  return SAMPLES;
}

async function openEditor(name, initial) {
  await loadSamples();
  const fns = S.functions || (await loadFunctions());
  const aggs = await api("aggregations");
  const isEdit = !!name;
  const d = {
    name: "", title: "", description: "", type: "metric", select: "", field: null, function: "avg", params: {},
    window: { type: "fixed", size: "15m", tz: "Europe/Rome" }, group_by: "asset", backfill: "24h", refresh_s: 60, unit: null,
    expression: "", inputs: {}, ...JSON.parse(JSON.stringify(initial || {})),
  };
  if (!d.window) d.window = { type: "fixed", size: "15m", tz: "Europe/Rome" };
  const root = document.getElementById("modal-root");
  root.innerHTML = `<div class="modal-backdrop"><div class="modal">
    <div class="modal-head"><h2>${isEdit ? `Edit <span class="mono">${esc(name)}</span>` : "New aggregation"}</h2><button class="icon-btn" id="x">${ICON.close}</button></div>
    <div class="modal-body">
      <div class="pane" id="form"></div>
      <div class="pane"><div class="row"><h3 style="margin:0">Preview</h3><span class="spacer"></span><span class="faint small" id="pv-range"></span></div>
        <div id="plan" style="margin-top:10px"></div><div id="pv-chart" style="min-height:240px;margin-top:8px"></div>
        <details style="margin-top:6px"><summary class="small muted" style="cursor:pointer">The definition is just data: this is the JSON that will be saved</summary><pre class="code light" id="json" style="margin-top:8px"></pre></details></div>
    </div>
    <div class="modal-foot"><span class="faint small" style="margin-right:auto" id="foot-msg">${isEdit ? "Saving creates a new version and the history is recomputed." : "After saving, AISEAM rebuilds the history and generates a REST route and an MCP tool."}</span>
      <button class="btn" id="cancel">Cancel</button><button class="btn btn-primary" id="save">${isEdit ? "Save new version" : "Create aggregation"}</button></div>
  </div></div>`;
  const close = () => { root.innerHTML = ""; if (location.hash.includes("new=1")) history.replaceState(null, "", "#/aggregations"); };
  el("x").onclick = close;
  el("cancel").onclick = close;
  let resolved = [];
  const form = document.getElementById("form");
  const fnOpts = (src) => fns.filter((f) => f.source === src).map((f) => `<option value="${f.name}" ${f.name === d.function ? "selected" : ""}>${esc(f.label)}${f.plugin ? " · plugin" : ""}</option>`).join("");
  const draw = () => {
    const fn = fns.find((f) => f.name === d.function);
    const fields = [...new Set(resolved.map((s) => s.field))];
    const cats = [...new Set(resolved.flatMap((s) => s.categories || []))];
    const w = d.window;
    form.innerHTML = `
      <div class="form-grid">
        <label class="field"><span>Name (identifier)</span><input id="f-name" value="${esc(d.name)}" ${isEdit ? "disabled" : ""} placeholder="e.g. cell_temperature_1h"><small>lowercase, digits and _ · becomes /agg/&lt;name&gt; and agg__&lt;name&gt;</small></label>
        <label class="field"><span>Title</span><input id="f-title" value="${esc(d.title)}" placeholder="How people and agents will read it"></label>
        <label class="field full"><span>Description</span><input id="f-desc" value="${esc(d.description)}" placeholder="Optional: goes into the MCP tool description"></label>
        <div class="field full"><span class="small" style="font-weight:600;color:var(--text-2)">Type</span><div class="seg" id="f-type" style="margin-top:4px">
          <button data-v="metric" class="${d.type === "metric" ? "on" : ""}">Metric over context series</button><button data-v="derived" class="${d.type === "derived" ? "on" : ""}">Derived from other aggregations</button></div></div>
      </div>
      <div class="divider"></div>
      ${d.type === "metric" ? `
      <div class="form-grid">
        <label class="field full"><span>Context selector</span><input id="f-select" class="mono" value="${esc(d.select || "")}" placeholder="${esc(SAMPLES.selector || "a/+/+/signal")}" list="sel-sugg">
          <small id="sel-info">+ = one level · # = everything below · a path without wildcards includes every series below it</small></label>
        <datalist id="sel-sugg">${SAMPLES.selectors.map((x) => `<option value="${esc(x)}">`).join("")}</datalist>
        ${fields.length > 1 ? `<label class="field"><span>Field</span><select id="f-field"><option value="">all fields</option>${fields.map((f) => `<option value="${esc(f)}" ${f === d.field ? "selected" : ""}>${esc(f)}</option>`).join("")}</select></label>` : ""}
        <label class="field"><span>Function</span><select id="f-fn"><optgroup label="Numeric series">${fnOpts("num")}</optgroup><optgroup label="State series">${fnOpts("state")}</optgroup></select>
          <small>${esc(fn ? fn.description : "")}</small></label>
        ${fn && Object.keys(fn.params).length ? Object.entries(fn.params).map(([k, spec]) => `<label class="field"><span>Parameter: ${esc(k)}${spec.required ? "" : " (optional)"}</span>
          ${k === "state" && cats.length ? `<select data-param="${k}">${spec.required ? "" : '<option value="">(any)</option>'}${cats.map((c) => `<option ${d.params[k] === c ? "selected" : ""}>${esc(c)}</option>`).join("")}</select>`
          : `<input data-param="${k}" value="${esc(d.params[k] ?? "")}">`}<small>${esc(spec.description || "")}</small></label>`).join("") : ""}
      </div>
      <div class="divider"></div>
      <div class="form-grid">
        <div class="field full"><span class="small" style="font-weight:600;color:var(--text-2)">Time window</span><div class="seg" id="f-wtype" style="margin-top:4px">
          ${[["fixed", "Fixed"], ["calendar", "Calendar"], ["shift", "Shifts"], ["rolling", "Rolling"]].map(([v, l]) => `<button data-v="${v}" class="${w.type === v ? "on" : ""}">${l}</button>`).join("")}</div></div>
        ${w.type === "fixed" || w.type === "rolling" ? `<label class="field"><span>Size</span><select id="f-size">${["1m", "5m", "15m", "30m", "1h", "6h", "8h", "12h", "1d"].map((s) => `<option ${s === w.size ? "selected" : ""}>${s}</option>`).join("")}</select></label>` : ""}
        ${w.type === "rolling" ? `<label class="field"><span>Step</span><select id="f-step">${["1m", "5m", "15m", "1h"].map((s) => `<option ${s === (w.step || "1m") ? "selected" : ""}>${s}</option>`).join("")}</select></label>` : ""}
        ${w.type === "calendar" ? `<label class="field"><span>Period</span><select id="f-unit">${[["day", "day"], ["week", "week"], ["month", "month"]].map(([v, l]) => `<option value="${v}" ${v === w.unit ? "selected" : ""}>${l}</option>`).join("")}</select></label>` : ""}
        ${w.type === "shift" ? `<label class="field full"><span>Shifts (local time)</span><textarea id="f-shifts" rows="4">${esc(JSON.stringify(w.shifts || DEFAULT_SHIFTS))}</textarea><small>Shifts that end after midnight are handled (22:00 → 06:00).</small></label>` : ""}
        <label class="field"><span>Time zone</span><input id="f-tz" value="${esc(w.tz || "Europe/Rome")}"></label>
        <label class="field"><span>Group by</span><select id="f-group">${["none", "series", ...S.levels].map((l) => `<option value="${l}" ${l === d.group_by ? "selected" : ""}>${{ none: "none (total)", series: "single series" }[l] || "context level: " + l}</option>`).join("")}</select></label>
      </div>` : `
      <div class="form-grid">
        <label class="field full"><span>Formula</span><input id="f-expr" class="mono" value="${esc(d.expression || "")}" placeholder="energy / (running / 3600)"><small>Allowed: + − × ÷ ** %, parentheses, min, max, abs, round, if_null</small></label>
        <div class="field full"><span class="small" style="font-weight:600;color:var(--text-2)">Inputs (same window and same grouping)</span>
          <div id="f-inputs" class="stack" style="margin-top:6px">${Object.entries(d.inputs).map(([k, v], i) => inputRow(i, k, v, aggs)).join("")}</div>
          <button class="btn btn-sm" id="add-input" style="margin-top:8px">${ICON.plus} Input</button></div>
        <label class="field"><span>Unit of the result</span><input id="f-unit-out" value="${esc(d.unit || "")}" placeholder="e.g. kWh/h"></label>
      </div>`}
      <div class="divider"></div>
      <div class="form-grid">
        <label class="field"><span>History to rebuild</span><select id="f-bf">${["12h", "24h", "2d", "3d", "7d", "30d"].map((s) => `<option ${s === d.backfill ? "selected" : ""}>${s}</option>`).join("")}</select><small>Beyond the data already in AISEAM, it is read from the source</small></label>
        <label class="field"><span>Refresh every (seconds)</span><input id="f-refresh" type="number" min="10" value="${d.refresh_s}"></label>
      </div>`;
    bind();
  };
  const inputRow = (i, k, v, list) => `<div class="row" data-row="${i}"><input class="mono" style="width:140px" data-alias value="${esc(k)}" placeholder="alias">
    <select data-src>${list.filter((a) => a.name !== name && a.definition.type !== "derived").map((a) => `<option value="${esc(a.name)}" ${a.name === v ? "selected" : ""}>${esc(a.name)}</option>`).join("")}</select>
    <button class="icon-btn" data-rm="${i}">${ICON.trash}</button></div>`;
  const val = (id) => { const e = document.getElementById(id); return e ? e.value : undefined; };
  const collect = () => {
    if (!isEdit) d.name = val("f-name").trim();
    d.title = val("f-title"); d.description = val("f-desc");
    d.backfill = val("f-bf"); d.refresh_s = +val("f-refresh") || 60;
    if (d.type === "metric") {
      d.select = val("f-select").trim();
      d.field = val("f-field") || null;
      d.function = val("f-fn");
      d.params = {};
      form.querySelectorAll("[data-param]").forEach((e) => { if (e.value !== "") d.params[e.dataset.param] = e.value; });
      const w = { type: d.window.type, tz: val("f-tz") || "Europe/Rome" };
      if (w.type === "fixed" || w.type === "rolling") w.size = val("f-size");
      if (w.type === "rolling") w.step = val("f-step");
      if (w.type === "calendar") w.unit = val("f-unit");
      if (w.type === "shift") { try { w.shifts = JSON.parse(val("f-shifts")); } catch { w.shifts = DEFAULT_SHIFTS; } }
      d.window = w;
      d.group_by = val("f-group");
      d.expression = null; d.inputs = {}; d.unit = null;
    } else {
      d.expression = val("f-expr");
      d.inputs = {};
      form.querySelectorAll("[data-row]").forEach((r) => { const k = r.querySelector("[data-alias]").value.trim(); if (k) d.inputs[k] = r.querySelector("[data-src]").value; });
      d.unit = val("f-unit-out") || null;
      d.select = null; d.function = null; d.window = null; d.params = {}; d.field = null;
    }
  };
  const payload = () => {
    const out = { ...d };
    if (out.type === "derived") { delete out.window; delete out.select; delete out.function; delete out.field; }
    else { delete out.expression; delete out.inputs; }
    Object.keys(out).forEach((k) => (out[k] === null || out[k] === "") && delete out[k]);
    if (!out.name) out.name = "draft_preview";
    return out;
  };
  let timer;
  const refresh = () => { clearTimeout(timer); timer = setTimeout(preview, 450); };
  const resolveSel = async () => {
    if (d.type !== "metric" || !d.select) { resolved = []; return; }
    try { resolved = await api(`context/resolve?selector=${encodeURIComponent(d.select)}`); } catch { resolved = []; }
    const info = document.getElementById("sel-info");
    if (info) info.innerHTML = resolved.length ? `<b style="color:var(--good-ink)">→ ${resolved.length} series</b> · ${esc([...new Set(resolved.map((s) => s.unit || s.dtype))].join(", "))}` : '<b style="color:var(--crit-ink)">→ no series</b>';
  };
  const bind = () => {
    form.querySelectorAll("input,select,textarea").forEach((e) => e.addEventListener(e.tagName === "SELECT" ? "change" : "input", () => { collect(); refresh(); }));
    const sel = document.getElementById("f-select");
    if (sel) sel.addEventListener("change", async () => { collect(); await resolveSel(); draw(); refresh(); });
    const fnSel = document.getElementById("f-fn");
    if (fnSel) fnSel.addEventListener("change", () => { collect(); draw(); refresh(); });
    el("f-type").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; collect(); d.type = b.dataset.v;
      if (d.type === "derived" && !Object.keys(d.inputs).length) d.inputs = { a: "", b: "" };
      if (d.type === "metric" && !d.window) d.window = { type: "fixed", size: "15m", tz: "Europe/Rome" };
      draw(); refresh(); };
    const wt = document.getElementById("f-wtype");
    if (wt) wt.onclick = (e) => { const b = e.target.closest("button"); if (!b) return; collect(); d.window = { type: b.dataset.v, tz: d.window.tz, size: d.window.size || "15m", unit: "day", step: "5m" }; draw(); refresh(); };
    const add = document.getElementById("add-input");
    if (add) add.onclick = (e) => { e.preventDefault(); collect(); d.inputs["x" + Object.keys(d.inputs).length] = ""; draw(); };
    form.querySelectorAll("[data-rm]").forEach((b) => (b.onclick = (e) => { e.preventDefault(); b.closest("[data-row]").remove(); collect(); draw(); refresh(); }));
  };
  const previewRange = () => {
    const w = d.window || {};
    if (d.type === "derived" || w.type === "shift" || w.type === "calendar") return "now-3d";
    const size = w.size || "15m";
    return /^(1m|5m|15m)$/.test(size) ? "now-6h" : "now-24h";
  };
  async function preview() {
    collect();
    setText("json", JSON.stringify(payload(), null, 2));
    const planBox = document.getElementById("plan");
    const from = previewRange();
    setText("pv-range", `computed on the fly over the last ${from.replace("now-", "")}`);
    try {
      const r = await api(`aggregations/preview?from=${from}&max_rows=3000`, { method: "POST", body: payload() });
      const p = r.plan;
      planBox.innerHTML = (p.errors || []).map((e) => `<div class="msg err"><span class="ico">✕</span>${esc(e)}</div>`).join("") +
        (p.warnings || []).map((w) => `<div class="msg warn"><span class="ico">!</span>${esc(w)}</div>`).join("") +
        (p.ok ? `<div class="msg ok"><span class="ico">✓</span><span>${p.type === "derived" ? `Valid derived aggregation · ${esc(p.window_text || "")}` :
          `${p.series_count} series · ${p.groups.length} groups · ${num(p.windows)} windows in the history · cost <b class="cost-${p.cost.class}">${p.cost.class}</b> (${num(p.cost.partial_rows)} partials)`}${p.unit ? ` · unit ${esc(p.unit)}` : ""}</span></div>` : "");
      const box = document.getElementById("pv-chart");
      if (!p.ok) { box.innerHTML = ""; return; }
      const rows = r.rows;
      const groups = [...new Set(rows.map((x) => x.grp))].sort();
      const label = groupLabeler(groups);
      const wtype = (d.window || p.window || {}).type;
      if (wtype === "fixed" || wtype === "rolling") {
        const labels = {}; rows.forEach((x) => (labels[x.window_start] = x.label));
        Charts.line(box, { series: groups.slice(0, 8).map((g) => ({ name: label(g), points: rows.filter((x) => x.grp === g).map((x) => [x.window_start, x.value]) })), unit: p.unit, height: 250, labels });
      } else {
        const labs = [...new Set(rows.map((x) => x.label))];
        Charts.bars(box, { labels: labs, series: groups.slice(0, 8).map((g) => ({ name: label(g), values: labs.map((l) => (rows.find((x) => x.grp === g && x.label === l) || {}).value ?? null) })), unit: p.unit, height: 250 });
      }
      if (groups.length > 8) box.insertAdjacentHTML("beforeend", `<div class="small muted" style="margin-top:6px">Showing 8 of ${groups.length} groups: the others are in the results.</div>`);
    } catch (e) { planBox.innerHTML = `<div class="msg err"><span class="ico">✕</span>${esc(e.message)}</div>`; el("pv-chart").innerHTML = ""; }
  }
  el("save").onclick = async () => {
    collect();
    const btn = document.getElementById("save"); btn.disabled = true;
    try {
      const body = payload();
      const r = isEdit ? await api(`aggregations/${name}`, { method: "PUT", body }) : await api("aggregations", { method: "POST", body });
      toast(isEdit ? (r.changed ? `Saved v${r.version}: history being recomputed` : "No changes") : `Created ${r.name}: history being built, route and tool generated`);
      root.innerHTML = "";
      location.hash = `#/aggregations/${encodeURIComponent(body.name)}`;
      if (isEdit) route();
    } catch (e) { toast(e.message, true); btn.disabled = false; }
  };
  draw();
  await resolveSel();
  draw();
  preview();
}

/* ================================================================== ALARMS */
/* Rules on single signals or on aggregations. Alarms in force are listed here and served to other
   systems by REST, MCP and MQTT. Priority is shown by colour AND letter, never colour alone. */
const OP_TEXT = { gt: ">", ge: "≥", lt: "<", le: "≤", eq: "=", ne: "≠", stale: "no data for" };
function alarmStateText(a) {
  if (a.state === "returned") return "Back to normal · not acknowledged";
  return a.acked ? "Active · acknowledged" : "Active · not acknowledged";
}
function alarmTabs(on) {
  const t = [["", "In force"], ["rules", "Rules"], ["history", "History"], ["delivery", "API, MCP and MQTT"]];
  return `<div class="tabs page-tabs" role="tablist">${t.map(([k, l]) => `<a role="tab" href="#/alarms${k ? "/" + k : ""}" class="${on === k ? "on" : ""}">${l}</a>`).join("")}</div>`;
}
function alarmValue(a) {
  if (a.value == null) return '<span class="faint">no value</span>';
  const v = typeof a.value === "number" || /^-?\d+(\.\d+)?$/.test(String(a.value)) ? num(+a.value) : esc(a.value);
  return `<b class="mono">${v}</b>${a.unit && /^-?[\d.]+$/.test(String(a.value)) ? ` <span class="faint">${esc(a.unit)}</span>` : ""}`;
}
function subjectLink(a) {
  const shown = a.kind === "aggregation" ? tail(a.subject, 3) : tail(a.subject, 4);
  const href = a.kind === "aggregation" ? `#/aggregations/${encodeURIComponent(a.aggregation || "")}` : `#/context?path=${encodeURIComponent(a.node_path || a.subject)}`;
  return `<a class="mono small" href="${href}" title="${esc(a.subject)}">${esc(shown)}</a>`;
}
async function pageAlarms(parts, params) {
  if (parts[0] === "rules") return parts[1] ? pageAlarmRule(parts[1]) : pageAlarmRules(params);
  if (parts[0] === "history") return pageAlarmHistory(params);
  if (parts[0] === "delivery") return pageAlarmDelivery();
  const ui = { sev: params.severity || "", q: "", unacked: false, sel: new Set() };
  app.innerHTML = `
  <div class="page-head"><div><h1>Alarms</h1>
    <div class="sub">Alarms in force, most severe first. An alarm stays listed until it is back to normal and someone has acknowledged it. Other systems read the same list through the API, the MCP server or MQTT.</div></div>
    <div class="actions"><button class="btn" id="al-ack-sel" disabled>Acknowledge selected</button><button class="btn" id="al-ack-all">Acknowledge all</button>
      <a class="btn btn-primary" href="#/alarms/rules?new=1">${ICON.plus} Alarm rule</a></div></div>
  ${alarmTabs("")}
  <div class="al-counts" id="al-counts"></div>
  <div class="card" style="margin-top:8px"><div class="card-head"><div class="row wrap"><div class="chips" id="al-sev"></div>
      <label class="check small"><input type="checkbox" id="al-unacked"> Not acknowledged only</label></div>
      <div class="search" style="width:260px">${ICON.search}<input id="al-q" placeholder="Filter by alarm, path or message"></div></div>
    <div class="table-wrap" id="al-table"></div></div>`;
  let data = { summary: { by_severity: {} }, alarms: [] };
  const draw = () => {
    const s = data.summary;
    el("al-counts").innerHTML = SEV.map((k) => `<a class="tile al-tile ${s.by_severity[k] ? "has" : ""}" href="#/alarms?severity=${k}">
        <div class="label">${sevChip(k)} ${SEV_LABEL[k]}</div><div class="value">${s.by_severity[k] || 0}</div></a>`).join("")
      + `<div class="tile"><div class="label">Not acknowledged</div><div class="value">${s.unacked || 0}</div></div>
         <div class="tile"><div class="label">Rules</div><div class="value"><a href="#/alarms/rules">${s.rules || 0}</a></div></div>`;
    el("al-sev").innerHTML = [["", "All"], ...SEV.map((k) => [k, SEV_LABEL[k]])].map(([k, l]) => `<button class="chip ${ui.sev === k ? "on" : ""}" data-sev="${k}">${k ? sevChip(k) + " " : ""}${l}</button>`).join("");
    const q = ui.q.toLowerCase();
    const rows = data.alarms.filter((a) => (!ui.sev || a.severity === ui.sev) && (!ui.unacked || !a.acked)
      && (!q || `${a.title} ${a.subject} ${a.message} ${a.rule}`.toLowerCase().includes(q)));
    el("al-table").innerHTML = rows.length ? `<table class="al-table"><thead><tr><th style="width:26px"><input type="checkbox" id="al-all" aria-label="Select all"></th><th>Prio</th><th>State</th><th>Alarm</th><th>Where</th><th class="num">Value</th><th>Limit</th><th>Since</th><th>Acknowledged</th></tr></thead><tbody>
      ${rows.map((a) => `<tr class="al-row ${a.state} ${a.acked ? "acked" : "unacked"}">
        <td><input type="checkbox" data-sel="${a.id}" ${ui.sel.has(a.id) ? "checked" : ""} ${a.acked ? "disabled" : ""} aria-label="Select"></td>
        <td>${sevChip(a.severity)}</td>
        <td class="small nowrap"><span class="al-state">${esc(alarmStateText(a))}</span></td>
        <td><a href="#/alarms/rules/${encodeURIComponent(a.rule)}" style="font-weight:600">${esc(a.title)}</a>${a.note ? `<div class="small muted">${esc(a.note)}</div>` : ""}</td>
        <td>${subjectLink(a)}</td>
        <td class="num nowrap">${alarmValue(a)}</td>
        <td class="small nowrap">${esc(a.condition_text)}</td>
        <td class="small nowrap" title="${esc(dt(a.raised_at))}">${hm(a.raised_at)}<div class="faint">${ago(a.raised_at)}${a.count > 1 ? ` · ${a.count}×` : ""}</div></td>
        <td class="small nowrap">${a.acked ? `${esc(a.acked_by || "")}<div class="faint">${ago(a.acked_at)}</div>` : `<button class="btn btn-sm" data-ack="${a.id}">Acknowledge</button>`}</td></tr>`).join("")}
      </tbody></table>` : `<div class="empty">${data.alarms.length ? "No alarm matches the filter" : "No alarm in force. Rules keep watching: see Rules."}</div>`;
    el("al-ack-sel").disabled = !ui.sel.size;
  };
  const load = async () => { try { data = await api("alarms"); } catch { return; } if (document.getElementById("al-table")) draw(); };
  const ack = async (ids, all) => {
    try {
      const r = await api("alarms/ack", { method: "POST", body: all ? { all: true, by: "operator (GUI)" } : { ids, by: "operator (GUI)" } });
      toast(r.acknowledged.length ? `${r.acknowledged.length} alarm(s) acknowledged` : "Nothing to acknowledge");
      ui.sel.clear(); load();
    } catch (e) { toast(e.message, true); }
  };
  el("al-sev").onclick = (e) => { const b = e.target.closest("[data-sev]"); if (b) { ui.sev = b.dataset.sev; draw(); } };
  el("al-unacked").onchange = (e) => { ui.unacked = e.target.checked; draw(); };
  el("al-q").oninput = (e) => { ui.q = e.target.value; draw(); };
  el("al-ack-all").onclick = () => ack([], true);
  el("al-ack-sel").onclick = () => ack([...ui.sel]);
  el("al-table").onclick = (e) => {
    const b = e.target.closest("[data-ack]");
    if (b) { b.disabled = true; return ack([b.dataset.ack]); }
  };
  el("al-table").onchange = (e) => {
    if (e.target.id === "al-all") { data.alarms.filter((a) => !a.acked).forEach((a) => (e.target.checked ? ui.sel.add(a.id) : ui.sel.delete(a.id))); return draw(); }
    const c = e.target.closest("[data-sel]");
    if (c) { c.checked ? ui.sel.add(c.dataset.sel) : ui.sel.delete(c.dataset.sel); el("al-ack-sel").disabled = !ui.sel.size; }
  };
  every(3000, load);
}

async function pageAlarmRules(params) {
  app.innerHTML = `
  <div class="page-head"><div><h1>Alarms</h1>
    <div class="sub">A rule watches the signals a selector matches (one alarm per signal) or the groups of an aggregation (one alarm per group). It fires when its condition holds for the delay, and clears once the value is back past the limit by the deadband.</div></div>
    <div class="actions"><button class="btn btn-primary" id="ar-new">${ICON.plus} Alarm rule</button></div></div>
  ${alarmTabs("rules")}
  <div class="card"><div class="card-head"><div class="search" style="width:300px">${ICON.search}<input id="ar-q" placeholder="Filter by name, signal or aggregation"></div><span class="faint small" id="ar-count"></span></div>
    <div class="table-wrap" id="ar-list"></div></div>`;
  let rows = [];
  const draw = () => {
    const q = (document.getElementById("ar-q") || { value: "" }).value.toLowerCase();
    const shown = rows.filter((r) => !q || JSON.stringify(r.definition).toLowerCase().includes(q));
    setText("ar-count", `${shown.length} of ${rows.length}`);
    el("ar-list").innerHTML = shown.length ? `<table><thead><tr><th>Prio</th><th>Rule</th><th>Watches</th><th>Condition</th><th class="num">In force</th><th>Enabled</th><th>Owner</th><th></th></tr></thead><tbody>
      ${shown.map((r) => { const d = r.definition; return `<tr class="clickable" data-name="${esc(r.name)}">
        <td>${sevChip(d.severity)}</td>
        <td><div style="font-weight:600">${esc(d.title || r.name)}</div><div class="mono small faint">${esc(r.name)}</div>${r.error ? `<div class="small" style="color:var(--crit-ink)">${esc(r.error)}</div>` : ""}</td>
        <td>${d.target === "aggregation" ? `<span class="badge primary">aggregation</span> <a class="mono small" href="#/aggregations/${encodeURIComponent(d.aggregation)}">${esc(d.aggregation)}</a> <span class="faint small">${d.window === "last_complete" ? "last complete window" : "window in progress"}</span>`
          : `<span class="badge">signals</span> <span class="mono small">${esc(tail(d.select, 4))}</span>${d.field ? ` <span class="mono small faint">${esc(d.field)}</span>` : ""}`}</td>
        <td class="small">${esc(r.condition_text)}${d.deadband ? ` <span class="faint">· deadband ${num(d.deadband)}</span>` : ""}</td>
        <td class="num">${r.active ? `<b>${r.active}</b>` : "0"}${r.unacked ? ` <span class="faint small">(${r.unacked} not acked)</span>` : ""}</td>
        <td><label class="switch" title="${d.enabled ? "Disable" : "Enable"}"><input type="checkbox" data-toggle="${esc(r.name)}" ${d.enabled ? "checked" : ""}><i></i></label></td>
        <td>${ownerBadge(r.owner)}</td>
        <td class="nowrap"><button class="icon-btn" data-edit="${esc(r.name)}" title="Edit">${ICON.edit}</button><button class="icon-btn" data-del="${esc(r.name)}" title="Delete">${ICON.trash}</button></td></tr>`; }).join("")}
      </tbody></table>` : `<div class="empty">${rows.length ? "No rule matches the filter" : "No alarm rules yet: add one"}</div>`;
  };
  const load = async () => { rows = await api("alarms/rules"); if (document.getElementById("ar-list")) draw(); };
  el("ar-q").oninput = draw;
  el("ar-new").onclick = () => openAlarmEditor(null, {}, load);
  el("ar-list").onchange = async (e) => {
    const t = e.target.closest("[data-toggle]"); if (!t) return;
    const r = rows.find((x) => x.name === t.dataset.toggle);
    try { await api(`alarms/rules/${encodeURIComponent(r.name)}`, { method: "PUT", body: { ...r.definition, enabled: t.checked } }); toast(`${r.definition.title || r.name}: ${t.checked ? "enabled" : "disabled"}`); }
    catch (err) { toast(err.message, true); }
    load();
  };
  el("ar-list").onclick = async (e) => {
    if (e.target.closest(".switch")) return;
    const ed = e.target.closest("[data-edit]"), del = e.target.closest("[data-del]");
    if (ed) { e.stopPropagation(); const r = rows.find((x) => x.name === ed.dataset.edit); return openAlarmEditor(r.name, r.definition, load); }
    if (del) { e.stopPropagation(); if (await deleteAlarmRule(del.dataset.del)) load(); return; }
    const tr = e.target.closest("tr[data-name]");
    if (tr) location.hash = `#/alarms/rules/${encodeURIComponent(tr.dataset.name)}`;
  };
  every(5000, load);
  if (params.new) openAlarmEditor(null, { target: params.aggregation ? "aggregation" : "signal", select: params.select || "", aggregation: params.aggregation || "" }, load);
}
async function deleteAlarmRule(name) {
  if (!confirm(`Delete the alarm rule "${name}"? Its alarms in force end at once.`)) return false;
  try { await api(`alarms/rules/${encodeURIComponent(name)}`, { method: "DELETE" }); toast(`Alarm rule ${name} deleted`); return true; }
  catch (e) { toast(e.message, true); return false; }
}

async function pageAlarmRule(name) {
  const r = await api(`alarms/rules/${encodeURIComponent(name)}`);
  const d = r.definition;
  const prefix = (await api("alarms/mqtt").catch(() => ({ config: { prefix: "aiseam/alarms" } }))).config.prefix;
  app.innerHTML = `
  <div class="page-head"><div><div class="small muted"><a href="#/alarms/rules">Alarm rules</a> / ${esc(name)}</div>
      <div class="row wrap" style="margin-top:4px">${sevChip(d.severity)}<h1>${esc(d.title || name)}</h1>${ownerBadge(r.owner)}${d.enabled ? "" : '<span class="badge warn">disabled</span>'}</div>
      ${d.description ? `<div class="sub">${esc(d.description)}</div>` : ""}</div>
    <div class="actions"><button class="btn" id="r-edit">${ICON.edit} Edit</button><button class="btn btn-danger" id="r-del">${ICON.trash} Delete</button></div></div>
  <div class="grid cols-3">
    <div class="card card-body"><h3>Rule</h3><dl class="kv">
      ${d.target === "aggregation" ? `<dt>Aggregation</dt><dd><a href="#/aggregations/${encodeURIComponent(d.aggregation)}">${esc(d.aggregation)}</a></dd><dt>Window</dt><dd>${d.window === "last_complete" ? "last complete window" : "window in progress"}</dd>`
        : `<dt>Signals</dt><dd class="mono small">${esc(d.select)}</dd>${d.field ? `<dt>Field</dt><dd class="mono">${esc(d.field)}</dd>` : ""}`}
      <dt>Condition</dt><dd>${esc(r.condition_text)}</dd>
      <dt>Deadband</dt><dd>${d.deadband ? num(d.deadband) : "—"}</dd>
      <dt>Priority</dt><dd>${sevChip(d.severity)} ${SEV_LABEL[d.severity]}</dd>
      ${d.message ? `<dt>Message</dt><dd>${esc(d.message)}</dd>` : ""}</dl></div>
    <div class="card card-body"><h3>Where other systems find it</h3>
      <p class="small muted">REST</p>${copyLine(`${location.origin}${API}/alarms?rule=${name}`, `${API}/alarms?rule=${name}`)}
      <p class="small muted" style="margin-top:6px">MCP tool</p>${copyLine(`get_active_alarms(rule="${name}")`)}
      <p class="small muted" style="margin-top:6px">MQTT topics (retained, one per alarm)</p>${copyLine(`${prefix}/active/${name}/#`)}</div>
    <div class="card card-body"><h3>Now</h3><dl class="kv" id="r-now"></dl></div>
  </div>
  <div class="grid cols-2" style="margin-top:8px">
    <div class="card"><div class="card-head"><h2>What it watches, right now</h2><span class="faint small" id="r-prev-sum"></span></div><div class="table-wrap" style="max-height:420px" id="r-prev"></div></div>
    <div class="card"><div class="card-head"><h2>Latest transitions</h2><a class="small" href="#/alarms/history?rule=${encodeURIComponent(name)}">Full history</a></div><div class="table-wrap" style="max-height:420px" id="r-hist"></div></div>
  </div>`;
  el("r-edit").onclick = () => openAlarmEditor(name, d, () => pageAlarmRule(name));
  el("r-del").onclick = async () => { if (await deleteAlarmRule(name)) location.hash = "#/alarms/rules"; };
  const load = async () => {
    const [x, p] = await Promise.all([api(`alarms/rules/${encodeURIComponent(name)}`), api("alarms/rules/preview", { method: "POST", body: d }).catch((e) => ({ error: e.message }))]);
    if (!document.getElementById("r-now")) return;
    el("r-now").innerHTML = `<dt>In force</dt><dd>${x.active}${x.unacked ? ` · ${x.unacked} not acknowledged` : ""}</dd>
      <dt>Watching</dt><dd>${p.subjects != null ? `${p.subjects} ${d.target === "aggregation" ? "groups" : "signals"}` : "—"}</dd>
      <dt>Over the limit now</dt><dd>${p.would_fire != null ? p.would_fire : "—"}${d.delay_s ? ` <span class="faint small">(fires after ${d.delay_s} s)</span>` : ""}</dd>
      ${x.error ? `<dt>Error</dt><dd style="color:var(--crit-ink)">${esc(x.error)}</dd>` : ""}`;
    const inForce = Object.fromEntries(x.alarms.map((a) => [a.subject, a]));
    setText("r-prev-sum", p.rows ? `${p.would_fire} of ${p.subjects} over the limit` : "");
    el("r-prev").innerHTML = p.error ? `<div class="card-body"><div class="msg err"><span class="ico">!</span>${esc(p.error)}</div></div>` : `<table><thead><tr><th>${d.target === "aggregation" ? "Group" : "Signal"}</th><th class="num">Value</th><th>Updated</th><th>Over the limit</th><th>Alarm</th></tr></thead><tbody>
      ${p.rows.map((v) => { const a = inForce[v.subject]; return `<tr><td class="mono small" title="${esc(v.subject)}">${esc(tail(v.subject, d.target === "aggregation" ? 2 : 3))}</td><td class="num">${alarmValue(v)}</td><td class="small faint">${v.at ? ago(v.at) : "—"}</td>
        <td>${v.would_fire ? '<span class="badge crit">yes</span>' : v.judged ? '<span class="faint">no</span>' : '<span class="faint">no value</span>'}</td>
        <td class="small">${a ? `${sevChip(a.severity)} ${esc(alarmStateText(a))}` : '<span class="faint">—</span>'}</td></tr>`; }).join("")}</tbody></table>`;
    el("r-hist").innerHTML = alarmHistoryTable(x.history, false);
  };
  every(5000, load);
}

function alarmHistoryTable(rows, showRule = true) {
  if (!rows.length) return '<div class="empty">No transitions yet</div>';
  const EV = { raised: ["crit", "raised"], returned: ["warn", "back to normal"], acknowledged: ["primary", "acknowledged"], normal: ["good", "ended"] };
  return `<table><thead><tr><th>Time</th><th>Event</th><th>Prio</th>${showRule ? "<th>Rule</th>" : ""}<th>Where</th><th class="num">Value</th><th>Detail</th></tr></thead><tbody>
    ${rows.map((e) => { const [c, l] = EV[e.event] || ["", e.event]; return `<tr><td class="small nowrap" title="${esc(dt(e.at))}">${hm(e.at)}<div class="faint">${ago(e.at)}</div></td>
      <td><span class="badge ${c}">${esc(l)}</span></td><td>${sevChip(e.severity)}</td>
      ${showRule ? `<td><a class="mono small" href="#/alarms/rules/${encodeURIComponent(e.rule)}">${esc(e.rule)}</a></td>` : ""}
      <td class="mono small" title="${esc(e.subject)}">${esc(tail(e.subject, 3))}</td><td class="num mono small">${e.value != null ? esc(/^-?\d+(\.\d+)?$/.test(e.value) ? num(+e.value) : e.value) : "—"}</td>
      <td class="small muted">${esc(e.message || "")}${e.by ? ` <span class="faint">· ${esc(e.by)}</span>` : ""}</td></tr>`; }).join("")}</tbody></table>`;
}

async function pageAlarmHistory(params) {
  const rules = await api("alarms/rules");
  app.innerHTML = `
  <div class="page-head"><div><h1>Alarms</h1><div class="sub">Every transition: raised, back to normal, acknowledged, ended. Newest first.</div></div></div>
  ${alarmTabs("history")}
  <div class="card"><div class="card-head"><div class="row"><select id="ah-rule" style="width:240px"><option value="">All rules</option>${rules.map((r) => `<option value="${esc(r.name)}" ${params.rule === r.name ? "selected" : ""}>${esc(r.definition.title || r.name)}</option>`).join("")}</select>
      <div class="seg" id="ah-range">${[["now-1h", "1 h"], ["now-24h", "24 h"], ["now-7d", "7 days"]].map(([v, l], i) => `<button data-v="${v}" class="${i === 1 ? "on" : ""}">${l}</button>`).join("")}</div></div><span class="faint small" id="ah-count"></span></div>
    <div class="table-wrap" style="max-height:640px" id="ah-table"></div></div>`;
  let range = "now-24h";
  const load = async () => {
    const rule = document.getElementById("ah-rule");
    if (!rule) return;
    const rows = await api(`alarms/history?limit=500&from=${encodeURIComponent(range)}${rule.value ? `&rule=${encodeURIComponent(rule.value)}` : ""}`);
    setText("ah-count", `${rows.length} transitions`);
    el("ah-table").innerHTML = alarmHistoryTable(rows);
  };
  el("ah-rule").onchange = load;
  el("ah-range").onclick = (e) => { const b = e.target.closest("button"); if (!b) return; range = b.dataset.v; document.querySelectorAll("#ah-range button").forEach((x) => x.classList.toggle("on", x === b)); load(); };
  every(10000, load);
}

async function pageAlarmDelivery() {
  const base = `${location.origin}${API}`;
  app.innerHTML = `
  <div class="page-head"><div><h1>Alarms</h1><div class="sub">Three ways for other systems to follow the alarms in force: ask the REST API, ask the MCP server (for AI agents), or subscribe to MQTT topics and be told as soon as something changes.</div></div></div>
  ${alarmTabs("delivery")}
  <div class="grid cols-3">
    <div class="card card-body"><h3>REST API</h3>
      <p class="small muted">Alarms in force, most severe first (filters: severity, rule, subject, unacked)</p>${copyLine(`curl ${base}/alarms?severity=critical,high`)}
      <p class="small muted" style="margin-top:6px">History of transitions</p>${copyLine(`curl "${base}/alarms/history?from=now-24h"`)}
      <p class="small muted" style="margin-top:6px">Acknowledge</p>${copyLine(`curl -X POST ${base}/alarms/ack -H "Content-Type: application/json" -d '{"ids":["<id>"],"by":"MES"}'`)}
      <p class="small" style="margin-top:8px"><a href="#/api">All alarm routes in the API page</a></p></div>
    <div class="card card-body"><h3>MCP server</h3>
      <p class="small muted">Tools an agent can call</p>
      <dl class="kv"><dt class="mono">get_active_alarms</dt><dd>what needs attention now</dd><dt class="mono">get_alarm_history</dt><dd>what happened</dd>
        <dt class="mono">list_alarm_rules</dt><dd>what is watched</dd><dt class="mono">define_alarm_rule</dt><dd>add a rule (dry run first)</dd>
        <dt class="mono">acknowledge_alarm</dt><dd>only when the user asks</dd></dl>
      <p class="small muted" style="margin-top:6px">Resource</p>${copyLine("aiseam://alarms/active")}
      <p class="small" style="margin-top:8px"><a href="#/mcp?tool=get_active_alarms">Try get_active_alarms</a></p></div>
    <div class="card card-body"><h3>MQTT <span id="mq-lamp"></span></h3><div id="mq-topics"></div></div>
  </div>
  <div class="grid cols-2" style="margin-top:8px">
    <div class="card"><div class="card-head"><h2>Broker</h2><span class="faint small">AISEAM is a client of the plant's broker</span></div><div class="card-body"><form id="mq-form" class="form-grid"></form><div id="mq-msg" style="margin-top:6px"></div></div></div>
    <div class="card"><div class="card-head"><h2>Latest messages sent</h2><span class="faint small" id="mq-count"></span></div><div class="table-wrap" id="mq-last"></div></div>
  </div>
  <div class="card" style="margin-top:8px"><div class="card-head"><h2>Message on an alarm topic</h2><span class="faint small">retained; an empty message removes the alarm when it is over</span></div>
    <div class="card-body"><pre class="code" id="mq-example">waiting for an alarm…</pre></div></div>`;
  let cfgDrawn = false;
  const drawForm = (c) => {
    el("mq-form").innerHTML = `
      <label class="field"><span>Send alarms on MQTT</span><select id="mq-enabled"><option value="true">yes</option><option value="false" ${c.enabled ? "" : "selected"}>no</option></select></label>
      <label class="field"><span>Topic prefix</span><input id="mq-prefix" value="${esc(c.prefix)}" class="mono"></label>
      <label class="field"><span>Host</span><input id="mq-host" value="${esc(c.host)}" class="mono"></label>
      <label class="field"><span>Port</span><input id="mq-port" type="number" value="${c.port}"></label>
      <label class="field"><span>User name</span><input id="mq-user" value="${esc(c.username || "")}" autocomplete="off"></label>
      <label class="field"><span>Password</span><input id="mq-pass" type="password" placeholder="${c.password_set ? "unchanged" : "none"}" autocomplete="new-password"></label>
      <label class="field"><span>QoS</span><select id="mq-qos">${[0, 1, 2].map((q) => `<option ${c.qos === q ? "selected" : ""}>${q}</option>`).join("")}</select></label>
      <label class="field"><span>TLS</span><select id="mq-tls"><option value="false">no</option><option value="true" ${c.tls ? "selected" : ""}>yes</option></select></label>
      <div class="row" style="grid-column:1/-1;justify-content:flex-end"><button class="btn btn-primary" type="submit">Save and connect</button></div>`;
  };
  el("mq-form").onsubmit = async (e) => {
    e.preventDefault();
    const body = { enabled: el("mq-enabled").value === "true", prefix: el("mq-prefix").value, host: el("mq-host").value, port: +el("mq-port").value,
      username: el("mq-user").value, qos: +el("mq-qos").value, tls: el("mq-tls").value === "true" };
    if (el("mq-pass").value) body.password = el("mq-pass").value;
    try { const r = await api("alarms/mqtt", { method: "PUT", body }); toast(r.connected ? "Connected to the broker" : `Saved; not connected yet${r.last_error ? ": " + r.last_error : ""}`, !r.connected && body.enabled); cfgDrawn = false; load(); }
    catch (err) { toast(err.message, true); }
  };
  const load = async () => {
    let m;
    try { m = await api("alarms/mqtt"); } catch { return; }
    if (!document.getElementById("mq-topics")) return;
    const c = m.config;
    el("mq-lamp").innerHTML = `<span class="badge ${m.connected ? "good" : c.enabled ? "crit" : ""}">${m.connected ? "connected" : c.enabled ? "not connected" : "off"}</span>`;
    el("mq-topics").innerHTML = `<p class="small muted">Every alarm in force, at once and then every change</p>${copyLine(`mosquitto_sub -h ${c.host} -p ${c.port} -t '${m.topics.subscribe_all}' -v`)}
      <dl class="kv" style="margin-top:6px"><dt>One per alarm</dt><dd class="mono small">${esc(m.topics.active)}</dd><dt>Transitions</dt><dd class="mono small">${esc(m.topics.events)}</dd>
        <dt>Counts</dt><dd class="mono small">${esc(m.topics.summary)}</dd><dt>AISEAM online</dt><dd class="mono small">${esc(m.topics.status)}</dd></dl>
      ${m.last_error ? `<div class="msg err" style="margin-top:6px"><span class="ico">!</span>${esc(m.last_error)}</div>` : ""}`;
    if (!cfgDrawn) { drawForm(c); cfgDrawn = true; }
    setText("mq-count", `${num(m.published)} since start`);
    el("mq-last").innerHTML = m.last_published.length ? `<table><thead><tr><th>Time</th><th>Topic</th><th>Retained</th><th class="num">Bytes</th></tr></thead><tbody>
      ${m.last_published.map((p) => `<tr><td class="small nowrap">${hm(p.at)}</td><td class="mono small">${esc(p.topic)}</td><td class="small">${p.retained ? "yes" : "no"}</td><td class="num small">${p.bytes || '<span class="faint">empty: cleared</span>'}</td></tr>`).join("")}</tbody></table>` : '<div class="empty">Nothing sent yet</div>';
    try {
      const a = (await api("alarms")).alarms[0];
      if (a) setText("mq-example", `topic   ${c.prefix}/active/${a.rule}/${a.subject}\nretain  true\n\n${JSON.stringify(a, null, 2)}`);
    } catch { /* keep the last example */ }
  };
  every(4000, load);
}

/* editor: target, condition, priority, with a live dry run of what the rule would say now */
async function openAlarmEditor(name, initial, done) {
  await loadSamples();
  const aggs = await api("aggregations").catch(() => []);
  const d = { target: "signal", condition: "gt", severity: "medium", deadband: 0, delay_s: 0, stale_s: 300, window: "current", enabled: true, ...initial };
  if (d.target === "aggregation" && !d.aggregation && aggs[0]) d.aggregation = aggs[0].name;
  const root = document.getElementById("modal-root");
  root.innerHTML = `<div class="modal-backdrop"><div class="modal" style="width:min(1100px,100%)">
    <div class="modal-head"><div><h2>${name ? `Edit alarm rule ${esc(name)}` : "New alarm rule"}</h2><div class="small muted">One alarm per signal, or per group of an aggregation</div></div><button class="icon-btn" id="ae-x">${ICON.close}</button></div>
    <div class="modal-body"><div class="pane"><div class="form-grid">
      <label class="field" style="grid-column:1/-1"><span>Title</span><input id="ae-title" value="${esc(d.title || "")}" placeholder="e.g. Press temperature above 75 °C"></label>
      <label class="field"><span>Name <span class="faint">identifier</span></span><input id="ae-name" class="mono" value="${esc(name || d.name || "")}" ${name ? "readonly" : ""} placeholder="press_temperature_high"></label>
      <label class="check small" style="align-self:end;padding-bottom:6px"><input type="checkbox" id="ae-enabled" ${d.enabled ? "checked" : ""}> Enabled</label>
      <div class="field" style="grid-column:1/-1"><span>Priority</span><div class="seg seg-sev" id="ae-sev">${SEV.map((k) => `<button type="button" data-v="${k}" class="${d.severity === k ? "on" : ""}">${sevChip(k)} ${SEV_LABEL[k]}</button>`).join("")}</div></div>
      <div class="field" style="grid-column:1/-1"><span>Watch</span><div class="seg" id="ae-target"><button type="button" data-v="signal" class="${d.target === "signal" ? "on" : ""}">Signals</button><button type="button" data-v="aggregation" class="${d.target === "aggregation" ? "on" : ""}">An aggregation</button></div></div>
      <div id="ae-sig" class="form-grid" style="grid-column:1/-1;${d.target === "signal" ? "" : "display:none"}">
        <label class="field" style="grid-column:1/-1"><span>Path or selector <span class="faint">+ one level, # every level below</span></span><input id="ae-select" class="mono" list="ae-sugg" value="${esc(d.select || "")}" placeholder="${esc(SAMPLES.selector || "a/+/+/signal")}"></label>
        <datalist id="ae-sugg">${SAMPLES.selectors.map((x) => `<option value="${esc(x)}">`).join("")}</datalist>
        <label class="field"><span>Field <span class="faint">only for nodes with several</span></span><input id="ae-field" class="mono" value="${esc(d.field || "")}" placeholder="e.g. acc-x"></label></div>
      <div id="ae-agg" class="form-grid" style="grid-column:1/-1;${d.target === "aggregation" ? "" : "display:none"}">
        <label class="field"><span>Aggregation</span><select id="ae-aggname">${aggs.map((a) => `<option value="${esc(a.name)}" ${d.aggregation === a.name ? "selected" : ""}>${esc(a.definition.title || a.name)}</option>`).join("")}</select></label>
        <label class="field"><span>Window</span><select id="ae-window"><option value="current">in progress (reacts during the window)</option><option value="last_complete" ${d.window === "last_complete" ? "selected" : ""}>last complete</option></select></label></div>
      <label class="field"><span>Condition</span><select id="ae-cond">${Object.entries({ gt: "greater than", ge: "greater than or equal to", lt: "less than", le: "less than or equal to", eq: "equal to", ne: "different from", stale: "no new value for" }).map(([k, l]) => `<option value="${k}" ${d.condition === k ? "selected" : ""}>${OP_TEXT[k]} ${l}</option>`).join("")}</select></label>
      <label class="field" id="ae-thr-f"><span>Limit</span><input id="ae-thr" list="ae-cats" value="${esc(d.threshold ?? "")}" placeholder="number, or a state such as FAULT"><datalist id="ae-cats"></datalist></label>
      <label class="field" id="ae-stale-f"><span>Seconds without data</span><input id="ae-stale" type="number" min="10" value="${d.stale_s}"></label>
      <label class="field" id="ae-db-f"><span>Deadband <span class="faint">to clear, back past the limit by</span></span><input id="ae-db" type="number" min="0" step="any" value="${d.deadband}"></label>
      <label class="field" id="ae-delay-f"><span>Delay <span class="faint">seconds the condition must hold</span></span><input id="ae-delay" type="number" min="0" value="${d.delay_s}"></label>
      <label class="field" style="grid-column:1/-1"><span>Message <span class="faint">optional; {subject} {value} {unit} {threshold}</span></span><input id="ae-msg" value="${esc(d.message || "")}" placeholder="written for you when empty"></label>
      <label class="field" style="grid-column:1/-1"><span>Description</span><input id="ae-desc" value="${esc(d.description || "")}"></label>
    </div></div>
    <div class="pane"><h3 style="margin-top:0">What it would say now</h3><div id="ae-prev" class="small"><div class="faint">Fill in what to watch and the condition</div></div></div></div>
    <div class="modal-foot"><span class="faint small" style="margin-right:auto" id="ae-err"></span><button class="btn" id="ae-cancel">Cancel</button><button class="btn btn-primary" id="ae-save">${name ? "Save" : "Create rule"}</button></div></div></div>`;
  const close = () => (root.innerHTML = "");
  el("ae-x").onclick = close; el("ae-cancel").onclick = close;
  const seg = (id, key) => { el(id).onclick = (e) => { const b = e.target.closest("[data-v]"); if (!b) return; d[key] = b.dataset.v; document.querySelectorAll(`#${id} [data-v]`).forEach((x) => x.classList.toggle("on", x === b)); sync(); }; };
  seg("ae-sev", "severity"); seg("ae-target", "target");
  const slug = (s) => s.toLowerCase().normalize("NFD").replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").replace(/^(\d)/, "a_$1").slice(0, 48);
  if (!name) el("ae-title").oninput = (e) => { const n = document.getElementById("ae-name"); if (!n.dataset.touched) n.value = slug(e.target.value); queue(); };
  el("ae-name").oninput = (e) => { e.target.dataset.touched = "1"; };
  const read = () => {
    const thr = document.getElementById("ae-thr").value.trim();
    const out = { name: document.getElementById("ae-name").value.trim(), title: document.getElementById("ae-title").value.trim(), description: document.getElementById("ae-desc").value.trim(),
      target: d.target, condition: document.getElementById("ae-cond").value, severity: d.severity, deadband: +document.getElementById("ae-db").value || 0,
      delay_s: parseInt(document.getElementById("ae-delay").value || "0", 10), stale_s: parseInt(document.getElementById("ae-stale").value || "300", 10),
      message: document.getElementById("ae-msg").value.trim(), enabled: document.getElementById("ae-enabled").checked };
    if (out.condition !== "stale") out.threshold = thr === "" ? null : /^-?\d+(\.\d+)?$/.test(thr) ? +thr : thr;
    if (d.target === "signal") { out.select = document.getElementById("ae-select").value.trim(); const f = document.getElementById("ae-field").value.trim(); if (f) out.field = f; }
    else { out.aggregation = document.getElementById("ae-aggname").value; out.window = document.getElementById("ae-window").value; }
    return out;
  };
  let timer = null, seq = 0;
  const queue = () => { clearTimeout(timer); timer = setTimeout(preview, 350); };
  const sync = () => {
    const c = document.getElementById("ae-cond").value;
    document.getElementById("ae-sig").style.display = d.target === "signal" ? "" : "none";
    document.getElementById("ae-agg").style.display = d.target === "aggregation" ? "" : "none";
    document.getElementById("ae-thr-f").style.display = c === "stale" ? "none" : "";
    document.getElementById("ae-db-f").style.display = ["gt", "ge", "lt", "le"].includes(c) ? "" : "none";
    document.getElementById("ae-stale-f").style.display = c === "stale" ? "" : "none";
    queue();
  };
  const preview = async () => {
    const body = read(), my = ++seq, box = document.getElementById("ae-prev");
    if (!box) return;
    if (!body.name || !/^[a-z][a-z0-9_]{2,48}$/.test(body.name)) body.name = "preview_rule";
    const missing = body.target === "signal" ? !body.select : !body.aggregation;
    if (missing || (body.condition !== "stale" && body.threshold == null)) {
      box.innerHTML = `<div class="faint">${missing ? "Say what to watch" : "Set the limit"} to see what the rule would say now</div>`;
      return;
    }
    let p;
    try { p = await api("alarms/rules/preview", { method: "POST", body }); }
    catch (e) { if (my === seq) box.innerHTML = `<div class="msg warn"><span class="ico">!</span>${esc(e.message)}</div>`; return; }
    if (my !== seq || !document.getElementById("ae-prev")) return;
    const cats = [...new Set(p.rows.filter((r) => r.dtype === "category" && r.value != null).map((r) => String(r.value)))];
    el("ae-cats").innerHTML = cats.map((x) => `<option value="${esc(x)}">`).join("");
    box.innerHTML = `<div class="row wrap" style="margin-bottom:6px"><b>${p.subjects}</b>&nbsp;${body.target === "aggregation" ? "groups" : "signals"} watched · <b>${p.would_fire}</b>&nbsp;over the limit now <span class="faint">(${esc(p.condition_text)})</span></div>
      ${p.subjects ? `<div class="table-wrap" style="max-height:380px"><table><thead><tr><th>${body.target === "aggregation" ? "Group" : "Signal"}</th><th class="num">Value</th><th>Updated</th><th></th></tr></thead><tbody>
      ${p.rows.map((v) => `<tr><td class="mono small" title="${esc(v.subject)}">${esc(tail(v.subject, body.target === "aggregation" ? 2 : 3))}</td><td class="num">${alarmValue(v)}</td><td class="faint small">${v.at ? ago(v.at) : "—"}</td><td>${v.would_fire ? '<span class="badge crit">would fire</span>' : ""}</td></tr>`).join("")}</tbody></table></div>`
        : `<div class="msg warn"><span class="ico">!</span>${body.target === "aggregation" ? "This aggregation has no results yet" : "No signal matches: check the path or selector"}</div>`}`;
  };
  ["ae-select", "ae-field", "ae-thr", "ae-db", "ae-delay", "ae-stale"].forEach((id) => { el(id).oninput = queue; });
  ["ae-cond", "ae-aggname", "ae-window"].forEach((id) => { el(id).onchange = sync; });
  el("ae-save").onclick = async () => {
    const body = read();
    try {
      if (name) await api(`alarms/rules/${encodeURIComponent(name)}`, { method: "PUT", body });
      else await api("alarms/rules", { method: "POST", body });
      toast(`${name ? "Saved" : "Created"} ${body.title || body.name}: evaluated at once, then after every cycle`);
      close(); if (done) done();
    } catch (e) { setText("ae-err", e.message); }
  };
  sync();
}

/* ================================================================== API */
async function pageAPI() {
  await loadSamples();
  app.innerHTML = `
  <div class="page-head"><div><h1>API</h1><div class="sub">The “Generated” sections change at runtime: one route per bound series and per aggregation. This page updates by itself.</div></div>
    <div class="actions"><a class="btn" href="/openapi.json" target="_blank">OpenAPI JSON</a><a class="btn btn-primary" href="/docs" target="_blank">Open Swagger UI</a></div></div>
  <div class="grid cols-3" id="api-tiles"></div>
  <div class="card" style="margin-top:8px"><div class="card-head filter-head"><div class="search" style="width:360px">${ICON.search}<input id="q" placeholder="Filter by path or description…"></div><div class="chips" id="tags"></div></div>
    <div id="eps"></div></div>`;
  let spec, seen = null, fresh = new Set(), activeTag = "", openSet = new Set();
  const render = () => {
    const q = document.getElementById("q").value.toLowerCase();
    const byTag = {};
    for (const [path, ops] of Object.entries(spec.paths)) for (const [method, op] of Object.entries(ops)) {
      const tag = (op.tags || ["other"])[0];
      if (activeTag && tag !== activeTag) continue;
      if (q && !(path.toLowerCase().includes(q) || (op.summary || "").toLowerCase().includes(q))) continue;
      (byTag[tag] = byTag[tag] || []).push({ path, method: method.toUpperCase(), op });
    }
    const order = (spec.tags || []).map((t) => t.name);
    const tags = Object.keys(byTag).sort((a, b) => order.indexOf(a) - order.indexOf(b));
    el("eps").innerHTML = tags.map((t) => `
      <div style="padding:12px 16px 6px;border-top:1px solid var(--border)" class="row"><h3 style="margin:0">${esc(t)}</h3><span class="faint small">${byTag[t].length}</span>
        ${t.startsWith("Generated") ? '<span class="badge new" style="animation:none">runtime</span>' : ""}</div>
      ${byTag[t].map((e) => `<details class="endpoint" data-key="${esc(e.method + " " + e.path)}" ${openSet.has(e.method + " " + e.path) ? "open" : ""}><summary><span class="method ${e.method}">${e.method}</span>
        <span class="ep-path">${esc(e.path)}</span>${fresh.has(e.path) ? '<span class="badge new">new</span>' : ""}<span class="ep-sum">${esc(e.op.summary || "")}</span></summary>
        <div class="ep-body" data-method="${e.method}" data-path="${esc(e.path)}"></div></details>`).join("")}`).join("") || '<div class="empty">No routes</div>';
    document.querySelectorAll("details.endpoint").forEach((det) => det.addEventListener("toggle", () => {
      const key = det.dataset.key;
      if (det.open) { openSet.add(key); fillEndpoint(det.querySelector(".ep-body"), spec); } else openSet.delete(key);
    }));
    document.querySelectorAll("details.endpoint[open] .ep-body").forEach((b) => fillEndpoint(b, spec));
  };
  const load = async () => {
    spec = await fetch("/openapi.json").then((r) => r.json());
    const paths = new Set(Object.keys(spec.paths));
    if (seen) {
      const added = [...paths].filter((p) => !seen.has(p));
      const removed = [...seen].filter((p) => !paths.has(p));
      added.forEach((p) => fresh.add(p));
      if (added.length || removed.length) toast(`Routes updated at runtime: +${added.length} / −${removed.length}`);
      if (!added.length && !removed.length && document.getElementById("eps").children.length) { seen = paths; return; }
    }
    seen = paths;
    const routes = await api("routes");
    const c = (k) => routes.filter((r) => r.kind === k).length;
    el("api-tiles").innerHTML = [["Static", c("static"), "written in the code"], ["Generated · Data", c("data"), "history and latest value for each series"], ["Generated · Aggregations", c("agg"), "one per defined aggregation"]]
      .map(([l, v, h]) => `<div class="card tile"><div class="label">${l}</div><div class="value">${v}</div><div class="hint">${h}</div></div>`).join("");
    const tagNames = [...new Set(Object.values(spec.paths).flatMap((o) => Object.values(o).map((x) => (x.tags || ["other"])[0])))];
    const order = (spec.tags || []).map((t) => t.name);
    tagNames.sort((a, b) => order.indexOf(a) - order.indexOf(b));
    el("tags").innerHTML = [`<span class="chip ${!activeTag ? "on" : ""}" data-tag="">All</span>`, ...tagNames.map((t) => `<span class="chip ${t === activeTag ? "on" : ""}" data-tag="${esc(t)}">${esc(t)}</span>`)].join("");
    render();
  };
  el("q").oninput = () => render();
  el("tags").onclick = (e) => { const c = e.target.closest("[data-tag]"); if (!c) return; activeTag = c.dataset.tag; document.querySelectorAll("#tags .chip").forEach((x) => x.classList.toggle("on", x === c)); render(); };
  every(5000, load);
}
function fillEndpoint(body, spec) {
  if (body.dataset.filled) return;
  body.dataset.filled = "1";
  const op = spec.paths[body.dataset.path][body.dataset.method.toLowerCase()];
  const params = op.parameters || [];
  const hasBody = !!op.requestBody;
  let example = "";
  if (hasBody) {
    const ref = op.requestBody.content?.["application/json"]?.schema?.$ref;
    if (ref && ref.endsWith("AggregationDef")) example = JSON.stringify({ name: "my_aggregation", title: "Test", select: SAMPLES.selector, function: "max", window: { type: "fixed", size: "1h" }, group_by: "line" }, null, 2);
    else example = "{}";
  }
  body.innerHTML = `${op.description ? `<div class="small muted" style="white-space:pre-wrap;margin-bottom:10px">${esc(op.description).replace(/```\w*\n([\s\S]*?)```/g, '<pre class="code light">$1</pre>').replace(/`([^`\n]+)`/g, "<code>$1</code>")}</div>` : ""}
    ${params.length ? `<div class="form-grid" style="max-width:720px">${params.map((p) => `<label class="field"><span>${esc(p.name)} <span class="faint">(${p.in}${p.required ? ", required" : ""})</span></span><input data-p="${esc(p.name)}" data-in="${p.in}" placeholder="${esc(p.description || p.schema?.type || "")}" value="${esc(defaultFor(p))}"></label>`).join("")}</div>` : ""}
    ${hasBody ? `<label class="field" style="max-width:720px;margin-top:10px"><span>Body JSON</span><textarea rows="8" data-body>${esc(example)}</textarea></label>` : ""}
    <div class="row" style="margin-top:10px"><button class="btn btn-primary btn-sm" data-try>Try it</button><span class="faint small" data-meta></span></div>
    <pre class="code" data-out style="margin-top:10px;display:none"></pre>`;
  body.querySelector("[data-try]").onclick = async () => {
    let url = body.dataset.path;
    const qs = new URLSearchParams();
    body.querySelectorAll("[data-p]").forEach((i) => {
      if (!i.value) return;
      if (i.dataset.in === "path") url = url.replace(`{${i.dataset.p}}`, encodeURIComponent(i.value));
      else qs.append(i.dataset.p, i.value);
    });
    const init = { method: body.dataset.method, headers: {} };
    const b = body.querySelector("[data-body]");
    if (b) { init.body = b.value; init.headers["Content-Type"] = "application/json"; }
    const t0 = performance.now();
    const out = body.querySelector("[data-out]");
    try {
      const r = await fetch(url + (qs.toString() ? "?" + qs : ""), init);
      const txt = await r.text();
      let pretty = txt; try { pretty = JSON.stringify(JSON.parse(txt), null, 2); } catch {}
      body.querySelector("[data-meta]").textContent = `HTTP ${r.status} · ${Math.round(performance.now() - t0)} ms · ${url}${qs.toString() ? "?" + qs : ""}`;
      out.style.display = "block";
      out.textContent = pretty.length > 30000 ? pretty.slice(0, 30000) + "\n… (truncated)" : pretty;
    } catch (e) { out.style.display = "block"; out.textContent = e.message; }
  };
}
function defaultFor(p) {
  if (p.name === "range") return "1h";
  if (p.name === "max_points") return "20";
  if (p.name === "last") return "5";
  if (p.name === "name") return SAMPLES.agg;
  if (p.name === "path") return SAMPLES.leaf;
  if (p.name === "q") return SAMPLES.name;
  if (p.name === "selector") return SAMPLES.group ? `${SAMPLES.group}/#` : "#";
  return "";
}

/* ================================================================== MCP */
async function pageMCP(_parts, params) {
  await loadSamples();
  app.innerHTML = `<div class="page-head"><div><h1>MCP server</h1><div class="sub">The same data, for agents. The <span class="mono">agg__*</span> tools are generated from the aggregations and change at runtime. Agents never see which adapters are plugged in.</div></div></div>
  <div class="grid cols-3" id="mcp-top"></div>
  <div class="grid cols-2" style="margin-top:8px">
    <div class="card"><div class="card-head"><h2>Tools</h2><span class="faint small" id="tool-count"></span></div><div class="table-wrap" id="tools"></div></div>
    <div class="stack">
      <div class="card"><div class="card-head"><h2>Playground</h2><span class="faint small">real call through an MCP client</span></div><div class="card-body" id="pg"></div></div>
      <div class="card"><div class="card-head"><h2>Resources</h2></div><div class="card-body" id="res"></div></div>
      <div class="card"><div class="card-head"><h2>Instructions for the agent</h2></div><div class="card-body"><pre class="code light" id="instr" style="white-space:pre-wrap"></pre></div></div>
    </div>
  </div>`;
  let info, seen = null, fresh = new Set(), selected = params.tool || "context_search";
  const load = async () => {
    info = await api("mcp/info");
    const names = new Set(info.tools.map((t) => t.name));
    if (seen) { const added = [...names].filter((n) => !seen.has(n)); added.forEach((n) => fresh.add(n)); if (added.length) toast(`New MCP tools: ${added.join(", ")}`); }
    const changed = !seen || seen.size !== names.size || [...names].some((n) => !seen.has(n));
    seen = names;
    if (!changed && document.getElementById("pg").children.length) return;
    const gen = info.tools.filter((t) => t.generated).length;
    const curl = `curl -s -X POST ${info.url} \\\n  -H 'Content-Type: application/json' \\\n  -H 'Accept: application/json, text/event-stream' \\\n  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'`;
    el("mcp-top").innerHTML = `
      <div class="card card-body"><h3>Endpoint</h3>${copyLine(info.url)}<dl class="kv" style="margin-top:6px"><dt>Transport</dt><dd>${esc(info.transport)}</dd><dt>Protocol</dt><dd>${esc(info.protocol)}</dd><dt>Tools</dt><dd>${info.tools.length - gen} static · ${gen} generated</dd></dl></div>
      <div class="card card-body"><div class="row"><h3 style="margin:0">Client configuration</h3><span class="spacer"></span><button class="icon-btn" data-copy='${esc(JSON.stringify(info.client_config, null, 2))}'>${ICON.copy}</button></div><pre class="code" style="margin-top:8px">${esc(JSON.stringify(info.client_config, null, 2))}</pre></div>
      <div class="card card-body"><div class="row"><h3 style="margin:0">Try from a terminal</h3><span class="spacer"></span><button class="icon-btn" data-copy="${esc(curl)}">${ICON.copy}</button></div><pre class="code" style="margin-top:8px;font-size:11.5px">${esc(curl)}</pre></div>`;
    setText("tool-count", `${info.tools.length} tools`);
    el("tools").innerHTML = `<table><tbody>${info.tools.map((t) => `<tr class="clickable" data-tool="${esc(t.name)}">
      <td><div class="row wrap"><span class="mono" style="font-weight:600">${esc(t.name)}</span>${t.generated ? '<span class="badge violet">generated</span>' : '<span class="badge">static</span>'}
        ${t.annotations?.readOnlyHint ? '<span class="badge good">read-only</span>' : ""}${t.annotations?.destructiveHint ? '<span class="badge crit">destructive</span>' : ""}${fresh.has(t.name) ? '<span class="badge new">new</span>' : ""}</div>
      <div class="small muted" style="margin-top:4px">${esc((t.description || "").slice(0, 220))}${(t.description || "").length > 220 ? "…" : ""}</div></td></tr>`).join("")}</tbody></table>`;
    el("tools").onclick = (e) => { const tr = e.target.closest("[data-tool]"); if (tr) { selected = tr.dataset.tool; playground(); } };
    el("res").innerHTML = info.resources.map((r) => `<div class="row" style="margin-bottom:6px"><span class="mono small">${esc(r.uri)}</span><span class="spacer"></span><span class="faint small">${esc(r.name)}</span></div>`).join("") +
      info.resource_templates.map((r) => `<div class="row"><span class="mono small">${esc(r.uri_template)}</span><span class="spacer"></span><span class="faint small">${esc(r.name)} (template)</span></div>`).join("");
    setText("instr", info.instructions);
    playground();
  };
  const playground = () => {
    const t = info.tools.find((x) => x.name === selected) || info.tools[0];
    selected = t.name;
    const props = t.input_schema.properties || {};
    const req = new Set(t.input_schema.required || []);
    const typeOf = (s) => s.type || (s.anyOf || []).map((x) => x.type).find((x) => x && x !== "null") || "string";
    const enumOf = (s) => s.enum || (s.anyOf || []).map((x) => x.enum).find(Boolean);
    const ratio = SAMPLES.state
      ? { select: SAMPLES.stateSelector, function: "ratio_in", params: { state: SAMPLES.state } }
      : { select: SAMPLES.selector, function: "avg" };
    const sample = { context_search: { query: SAMPLES.name }, context_browse: { path: SAMPLES.browse, depth: 1 },
      get_history: { path: SAMPLES.leaf, range: "6h", max_points: 20 },
      get_current: { path: SAMPLES.other },
      query_aggregate: { ...ratio, window: { type: "calendar", unit: "day" }, group_by: SAMPLES.level, from_time: "now-1d" },
      define_aggregation: { definition: { name: `${SAMPLES.level || "plant"}_sample_1h`, title: SAMPLES.state ? `${SAMPLES.state} share per ${SAMPLES.level}, hourly` : `Average ${SAMPLES.name} per ${SAMPLES.level}, hourly`, ...ratio, window: { type: "fixed", size: "1h" }, group_by: SAMPLES.level, backfill: "12h" }, dry_run: true },
      get_aggregation: { name: SAMPLES.agg, last: 3 }, job_status: { job_id: "" },
      get_active_alarms: { severity: "critical,high" }, get_alarm_history: { from_time: "now-6h", limit: 20 }, list_alarm_rules: {},
      define_alarm_rule: { definition: { name: `${SAMPLES.name.replace(/[^a-z0-9]+/g, "_") || "signal"}_high`, title: `${SAMPLES.name} above the limit`, target: "signal",
        select: SAMPLES.selector, condition: "gt", threshold: 0, severity: "medium" }, dry_run: true },
      acknowledge_alarm: { alarm_ids: [], comment: "" } }[t.name] || {};
    el("pg").innerHTML = `
      <label class="field"><span>Tool</span><select id="pg-tool">${info.tools.map((x) => `<option ${x.name === t.name ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select></label>
      <div class="small muted" style="margin:8px 0">${esc(t.description || "")}</div>
      <div class="form-grid">${Object.entries(props).map(([k, s]) => { const ty = typeOf(s), en = enumOf(s), v = sample[k] ?? s.default;
        const label = `<span>${esc(k)} <span class="faint">${esc(ty)}${req.has(k) ? ", required" : ""}</span></span>`;
        if (en) return `<label class="field">${label}<select data-a="${esc(k)}" data-t="enum"><option value="">—</option>${en.map((o) => `<option ${o === v ? "selected" : ""}>${esc(o)}</option>`).join("")}</select></label>`;
        if (ty === "boolean") return `<label class="field">${label}<select data-a="${esc(k)}" data-t="boolean"><option value="">—</option><option ${v === true ? "selected" : ""}>true</option><option ${v === false ? "selected" : ""}>false</option></select></label>`;
        if (ty === "object") return `<label class="field full">${label}<textarea rows="${v ? 7 : 2}" data-a="${esc(k)}" data-t="object">${v ? esc(JSON.stringify(v, null, 2)) : ""}</textarea></label>`;
        return `<label class="field">${label}<input data-a="${esc(k)}" data-t="${ty}" value="${esc(v ?? "")}"></label>`; }).join("")}</div>
      <div class="row" style="margin-top:6px"><button class="btn btn-primary" id="pg-run">Run tools/call</button><span class="faint small" id="pg-meta"></span></div>
      <details style="margin-top:6px"><summary class="small muted" style="cursor:pointer">JSON-RPC request</summary><pre class="code light" id="pg-req" style="margin-top:8px"></pre></details>
      <pre class="code" id="pg-out" style="margin-top:10px;display:none"></pre>`;
    el("pg-tool").onchange = (e) => { selected = e.target.value; playground(); };
    el("pg-run").onclick = async () => {
      const args = {};
      try {
        document.querySelectorAll("#pg [data-a]").forEach((i) => {
          if (i.value === "") return;
          const ty = i.dataset.t;
          args[i.dataset.a] = ty === "integer" ? parseInt(i.value, 10) : ty === "number" ? +i.value : ty === "boolean" ? i.value === "true" : ty === "object" ? JSON.parse(i.value) : i.value;
        });
      } catch (e) { return toast("Invalid JSON: " + e.message, true); }
      const btn = document.getElementById("pg-run"); btn.disabled = true;
      try {
        const r = await api("mcp/call", { method: "POST", body: { tool: selected, arguments: args } });
        el("pg-meta").innerHTML = `${r.is_error ? '<span class="badge crit">isError</span>' : '<span class="badge good">ok</span>'} ${r.ms} ms`;
        setText("pg-req", JSON.stringify(r.request, null, 2));
        const out = document.getElementById("pg-out"); out.style.display = "block";
        const txt = JSON.stringify(r.result, null, 2);
        out.textContent = txt.length > 30000 ? txt.slice(0, 30000) + "\n… (truncated)" : txt;
        if (selected === "define_aggregation" && !r.is_error && r.result.created) toast(`Created by an agent: ${r.result.created} — the tool ${r.result.tool} appears in a few seconds`);
      } catch (e) { toast(e.message, true); }
      btn.disabled = false;
    };
  };
  every(5000, load);
}

/* ================================================================== JOBS */
async function pageJobs() {
  app.innerHTML = `<div class="page-head"><div><h1>Jobs and events</h1><div class="sub">History rebuilds and ingestion. Each job has an id that can be polled, like MCP Tasks (tool job_status).</div></div></div>
  <div class="card"><div class="card-head"><h2>Jobs</h2></div><div class="table-wrap" id="jobs"></div></div>
  <div class="card" style="margin-top:8px"><div class="card-head"><h2>Events</h2></div><ul class="feed" id="feed"></ul></div>`;
  every(3000, async () => {
    renderJobs(document.getElementById("jobs"), await api("jobs?limit=100"));
    el("feed").innerHTML = (await api("events?limit=200")).map(feedItem).join("");
  });
}
