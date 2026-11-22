/* RERA Inspector - single page frontend (vanilla JS + Chart.js) */
const USER_ID = 1;          // demo buyer
const REVIEWER_ID = 3;      // demo reviewer
const $app = document.getElementById("app");
const charts = [];

// ---------------------------------------------------------------- helpers
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v, d = 1) => (v === null || v === undefined || v === "" ? "—" : Number(v).toFixed(d));
const fdate = (v) => (v ? new Date(v).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : "—");
const crore = (v) => (v === null || v === undefined ? "—" : "₹" + (Number(v) / 1e7).toFixed(2) + " Cr");
const band = (b) => (b ? `<span class="pill ${esc(b)}">${esc(b)}</span>` : '<span class="pill neutral">Unscored</span>');
const scoreColor = (s) => (s >= 75 ? "#1f8a5b" : s >= 50 ? "#b7791f" : "#c2412d");
const COMPONENTS = ["approval", "delay", "sales", "complaint", "builder"];

async function api(path, opts = {}) {
  const res = await fetch("/api" + path, opts);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || `Request failed (${res.status})`);
  return body;
}
const post = (path, data) => api(path, { method: "POST", headers: { "content-type": "application/json" }, body: data ? JSON.stringify(data) : undefined });

function toast(msg, err = false) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.className = "toast" + (err ? " err" : "");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.add("hidden"), 4200);
}

function chart(canvasId, config) {
  const el = document.getElementById(canvasId);
  if (!el || !window.Chart) return;
  charts.push(new Chart(el, config));
}
const baseOpts = (extra = {}) => ({ responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } }, ...extra });

// ---------------------------------------------------------------- router
const routes = {
  "": dashboard, projects: projectList, project: projectDetail, compare: comparePage,
  builders: builderList, builder: builderDetail, ai: aiWorkbench, watchlist: watchPage,
  sql: sqlPage, scoring: scoringPage,
};

async function render() {
  charts.splice(0).forEach((c) => c.destroy());
  const [route, arg] = location.hash.replace(/^#\/?/, "").split("/");
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.route === (route === "project" ? "projects" : route === "builder" ? "builders" : route)));
  $app.innerHTML = '<div class="loading">Loading…</div>';
  try {
    await (routes[route] || dashboard)(arg);
  } catch (e) {
    $app.innerHTML = `<div class="card"><h2>Something went wrong</h2><p class="muted">${esc(e.message)}</p></div>`;
  }
  refreshBadges();
}
window.addEventListener("hashchange", render);

async function refreshBadges() {
  try {
    const [s, n] = await Promise.all([api("/stats"), api(`/users/${USER_ID}/notifications`)]);
    const pb = document.getElementById("pending-badge");
    pb.textContent = s.totals.pending_reviews;
    pb.classList.toggle("hidden", !s.totals.pending_reviews);
    const unread = n.filter((x) => !x.is_read).length;
    const nb = document.getElementById("notif-badge");
    nb.textContent = unread;
    nb.classList.toggle("hidden", !unread);
    document.getElementById("ai-mode").innerHTML = s.ai_mode === "gemini"
      ? `AI engine: <b>Gemini (Vertex AI)</b><br><span class="mono">${esc(s.ai_model)}</span>`
      : `AI engine: <b>Offline rule-based</b><br><span class="muted">Set GOOGLE_CLOUD_PROJECT to use Gemini</span>`;
  } catch (_) { /* badges are non-critical */ }
}

// ---------------------------------------------------------------- dashboard
async function dashboard() {
  const [s, list] = await Promise.all([api("/stats"), api("/projects")]);
  const t = s.totals;
  const bands = Object.fromEntries(s.bands.map((b) => [b.risk_band, b.n]));
  $app.innerHTML = `
    <div class="page-head"><div><h1>Dashboard</h1><div class="muted">Rule-based health scores computed in PostgreSQL, explained by AI</div></div></div>
    <div class="grid g5">
      ${[["Projects", t.projects], ["Promoters", t.promoters], ["Average score", t.avg_score], ["Open complaints", t.open_complaints], ["AI fields awaiting review", t.pending_reviews]]
        .map(([l, v]) => `<div class="card stat"><div class="label">${l}</div><div class="value">${esc(v ?? "—")}</div></div>`).join("")}
    </div>
    <div class="grid g3" style="margin-top:16px">
      <div class="card"><h2>Risk bands</h2><div class="chart-box sm"><canvas id="c-bands"></canvas></div></div>
      <div class="card"><h2>Most common red flags</h2><div class="chart-box sm"><canvas id="c-flags"></canvas></div></div>
      <div class="card"><h2>Average score by state</h2><div class="chart-box sm"><canvas id="c-state"></canvas></div></div>
    </div>
    <div class="grid g2" style="margin-top:16px">
      <div class="card"><h2>Highest risk projects</h2>${projectTable(list.slice().sort((a, b) => a.total_score - b.total_score).slice(0, 5), true)}</div>
      <div class="card"><h2>Healthiest projects</h2>${projectTable(list.slice(0, 5), true)}</div>
    </div>`;
  chart("c-bands", { type: "doughnut", data: { labels: ["Low", "Moderate", "High"], datasets: [{ data: [bands.Low || 0, bands.Moderate || 0, bands.High || 0], backgroundColor: ["#1f8a5b", "#d69e2e", "#c2412d"] }] }, options: baseOpts({ plugins: { legend: { position: "bottom" } }, cutout: "62%" }) });
  chart("c-flags", { type: "bar", data: { labels: s.top_flags.map((f) => f.flag_type.replaceAll("_", " ").toLowerCase()), datasets: [{ data: s.top_flags.map((f) => f.n), backgroundColor: "#2f5bd3", borderRadius: 4 }] }, options: baseOpts({ indexAxis: "y", scales: { x: { ticks: { precision: 0 } }, y: { ticks: { font: { size: 10 } } } } }) });
  chart("c-state", { type: "bar", data: { labels: s.by_state.map((x) => x.state), datasets: [{ data: s.by_state.map((x) => x.avg_score), backgroundColor: s.by_state.map((x) => scoreColor(x.avg_score)), borderRadius: 4 }] }, options: baseOpts({ scales: { y: { min: 0, max: 100 } } }) });
}

function projectTable(rows, compact = false) {
  if (!rows.length) return '<div class="empty">No projects match.</div>';
  return `<div class="table-wrap"><table><thead><tr><th>Project</th>${compact ? "" : "<th>Promoter</th><th>Location</th><th>Status</th><th class='num'>Progress</th><th class='num'>Open compl.</th>"}<th class="num">Score</th><th>Risk</th><th class="num">Flags</th></tr></thead><tbody>
    ${rows.map((p) => `<tr class="click" onclick="location.hash='#/project/${p.project_id}'">
      <td><div><b>${esc(p.name)}</b></div><div class="small muted mono">${esc(p.rera_reg_no)}</div></td>
      ${compact ? "" : `<td>${esc(p.promoter_name)}</td><td>${esc(p.locality)}<div class="small muted">${esc(p.state)}</div></td><td>${esc(p.status)}</td><td class="num">${num(p.pct_done, 0)}%</td><td class="num">${p.open_complaints}</td>`}
      <td class="num"><span class="score-chip" style="color:${scoreColor(p.total_score)}">${num(p.total_score)}</span></td>
      <td>${band(p.risk_band)}</td><td class="num">${p.flag_count ?? 0}</td></tr>`).join("")}
  </tbody></table></div>`;
}

// ---------------------------------------------------------------- project list
async function projectList() {
  const stats = await api("/stats");
  $app.innerHTML = `
    <div class="page-head"><div><h1>Projects</h1><div class="muted">Search verified project records</div></div></div>
    <div class="card">
      <div class="row" style="margin-bottom:14px">
        <input id="f-q" placeholder="Search name, promoter, RERA no, locality" style="flex:1;min-width:220px">
        <select id="f-state"><option value="">All states</option>${stats.by_state.map((s) => `<option>${esc(s.state)}</option>`).join("")}</select>
        <select id="f-band"><option value="">All risk bands</option><option>Low</option><option>Moderate</option><option>High</option></select>
        <select id="f-sort"><option value="score_desc">Score: high to low</option><option value="score_asc">Score: low to high</option><option value="name">Name</option></select>
      </div>
      <div id="p-table"></div>
    </div>`;
  const load = async () => {
    const qs = new URLSearchParams({ q: val("f-q"), state: val("f-state"), band: val("f-band"), sort: val("f-sort") });
    document.getElementById("p-table").innerHTML = projectTable(await api("/projects?" + qs));
  };
  ["f-q", "f-state", "f-band", "f-sort"].forEach((id) => document.getElementById(id).addEventListener(id === "f-q" ? "input" : "change", load));
  load();
}
const val = (id) => document.getElementById(id).value;

// ---------------------------------------------------------------- project detail
async function projectDetail(id) {
  const [d, hist, watch] = await Promise.all([api(`/projects/${id}`), api(`/projects/${id}/history`), api(`/users/${USER_ID}/watchlist`)]);
  const o = d.overview, s = d.score;
  const watching = watch.some((w) => w.project_id === o.project_id);
  const weights = Object.fromEntries(d.weights.map((w) => [w.component, Number(w.weight)]));
  $app.innerHTML = `
    <div class="page-head">
      <div><a href="#/projects" class="small">← Projects</a><h1>${esc(o.name)}</h1>
        <div class="muted"><span class="mono">${esc(o.rera_reg_no)}</span> · ${esc(o.project_type)} · ${esc(o.locality)}, ${esc(o.district)}, ${esc(o.state)} · by <a href="#/builder/${o.promoter_id}">${esc(o.promoter_name)}</a></div></div>
      <div class="row">
        <button id="b-watch">${watching ? "★ Watching" : "☆ Watch"}</button>
        <button id="b-rescore">Recompute score</button>
        <a href="#/compare/${o.project_id}"><button>Compare</button></a>
      </div>
    </div>
    <div class="grid g3">
      <div class="card" style="text-align:center">
        <h2 style="text-align:left">Health score</h2>
        <div class="gauge"><canvas id="c-gauge"></canvas><div class="center"><div><div class="big" style="color:${scoreColor(s?.total_score)}">${num(s?.total_score, 0)}</div><div class="muted small">out of 100</div></div></div></div>
        <div style="margin-top:8px">${band(s?.risk_band)}</div>
        <div class="small muted" style="margin-top:8px">Computed ${fdate(s?.computed_on)} · model ${esc(d.weights[0]?.version || "")}${d.rank ? ` · #${d.rank.rank_in_state} in ${esc(o.state)}` : ""}</div>
      </div>
      <div class="card span2">
        <h2>Score breakdown <span class="muted small">(component × weight)</span></h2>
        ${COMPONENTS.map((c) => { const v = Number(s?.[c + "_score"] ?? 0); return `<div class="comp"><div style="text-transform:capitalize">${c}</div><div class="bar"><div style="width:${v}%;background:${scoreColor(v)}"></div></div><div class="num"><b>${num(v, 0)}</b></div><div class="w">× ${num(weights[c], 2)}</div></div>`; }).join("")}
        <div class="small muted" style="margin-top:10px">The score comes only from SQL rules in <code>compute_health_score()</code>. AI explains it but never changes it.</div>
      </div>
    </div>
    <div class="grid g2" style="margin-top:16px">
      <div class="card"><h2>Red flags (${d.flags.length})</h2>${d.flags.length ? d.flags.map((f) => `<div class="flag ${esc(f.severity)}"><div class="row between"><span class="t">${esc(f.flag_type)}</span><span class="pill ${esc(f.severity)}">${esc(f.severity)}</span></div><div class="small">${esc(f.detail)}</div></div>`).join("") : '<div class="empty">No red flags raised by the rules.</div>'}</div>
      <div class="card"><div class="row between"><h2>AI risk explanation</h2><button class="sm primary" id="b-sum">${d.summary ? "Regenerate" : "Generate"}</button></div><div id="summary">${summaryHtml(d.summary)}</div></div>
    </div>
    <div class="card" style="margin-top:16px"><h2>Score history</h2><div class="chart-box"><canvas id="c-hist"></canvas></div></div>
    <div class="card" style="margin-top:16px">
      <div class="tabs" id="tabs">${["Overview", "Approvals", "Progress", "Sales & finance", "Complaints", "Legal & loans"].map((t, i) => `<button data-t="${i}" class="${i ? "" : "active"}">${t}</button>`).join("")}</div>
      <div id="tab-body"></div>
    </div>`;

  chart("c-gauge", { type: "doughnut", data: { datasets: [{ data: [s?.total_score || 0, 100 - (s?.total_score || 0)], backgroundColor: [scoreColor(s?.total_score), "#edf0f4"], borderWidth: 0 }] }, options: { cutout: "78%", rotation: -120, circumference: 240, plugins: { tooltip: { enabled: false } }, maintainAspectRatio: false } });
  chart("c-hist", {
    type: "line",
    data: { labels: hist.map((h) => fdate(h.computed_on)), datasets: [
      { label: "Total", data: hist.map((h) => h.total_score), borderColor: "#16191f", borderWidth: 2.5, tension: .25, pointRadius: 3 },
      ...COMPONENTS.map((c, i) => ({ label: c, data: hist.map((h) => h[c + "_score"]), borderColor: ["#2f5bd3", "#c2412d", "#1f8a5b", "#b7791f", "#7c3aed"][i], borderWidth: 1.2, borderDash: [4, 3], pointRadius: 0, tension: .25 })),
    ] },
    options: baseOpts({ plugins: { legend: { display: true, position: "bottom", labels: { boxWidth: 12 } } }, scales: { y: { min: 0, max: 100 } } }),
  });

  const tabs = [() => tabOverview(d), () => tabApprovals(d), () => tabProgress(d), () => tabSales(d), () => tabComplaints(d), () => tabLegal(d)];
  const showTab = (i) => {
    document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", +b.dataset.t === i));
    charts.splice(2).forEach((c) => c.destroy());
    document.getElementById("tab-body").innerHTML = tabs[i]();
    if (i === 2) progressCharts(d);
    if (i === 3) salesCharts(d);
    if (i === 4) bindComplaintButtons(id);
  };
  document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => showTab(+b.dataset.t)));
  showTab(0);

  document.getElementById("b-watch").onclick = async () => {
    await api(`/users/${USER_ID}/watchlist/${id}`, { method: watching ? "DELETE" : "POST" });
    toast(watching ? "Removed from watchlist" : "Added to watchlist. You will be notified when the score moves by 5+ points.");
    render();
  };
  document.getElementById("b-rescore").onclick = async () => {
    const r = await post(`/projects/${id}/score`);
    toast(`New score ${num(r.total_score)} (${r.risk_band})`);
    render();
  };
  document.getElementById("b-sum").onclick = async (e) => {
    e.target.disabled = true; e.target.textContent = "Generating…";
    try {
      await post(`/projects/${id}/summary`);
      const fresh = await api(`/projects/${id}`);
      document.getElementById("summary").innerHTML = summaryHtml(fresh.summary);
    } catch (err) { toast(err.message, true); }
    e.target.disabled = false; e.target.textContent = "Regenerate";
  };
}

function summaryHtml(s) {
  if (!s) return '<div class="empty">No AI explanation yet. Generate one from the verified records and flags.</div>';
  let d;
  try { d = JSON.parse(s.summary_text); } catch (_) { d = { summary: s.summary_text }; }
  return `<div class="summary-box">${esc(d.summary)}</div>
    ${d.key_risks?.length ? `<h3 style="margin-top:14px">Key risks</h3><ul>${d.key_risks.map((r) => `<li><span class="mono small">${esc(r.flag_type)}</span> — ${esc(r.explanation)}</li>`).join("")}</ul>` : ""}
    ${d.positives?.length ? `<h3>Positives</h3><ul>${d.positives.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>` : ""}
    ${d.questions_to_ask?.length ? `<h3>Questions to ask</h3><ul>${d.questions_to_ask.map((q) => `<li>${esc(q)}</li>`).join("")}</ul>` : ""}
    <div class="small muted">Generated ${fdate(s.created_on)} by <span class="mono">${esc(s.model_name)}</span>. AI interpretation of verified data; check before relying on it.</div>`;
}

function tabOverview(d) {
  const o = d.overview, p = d.promoter, e = d.escrow;
  return `<div class="grid g2"><div><h3>Project</h3><dl class="kv">
      <dt>Status</dt><dd>${esc(o.status)}</dd><dt>Type</dt><dd>${esc(o.project_type)}</dd><dt>Total units</dt><dd>${o.total_units}</dd>
      <dt>Start date</dt><dd>${fdate(o.start_date)}</dd><dt>Promised completion</dt><dd>${fdate(o.promised_completion)}</dd>
      <dt>Registration valid to</dt><dd>${fdate(o.reg_valid_upto)}</dd><dt>Construction done</dt><dd>${num(o.pct_done, 1)}%</dd>
      <dt>Address</dt><dd>${esc(o.locality)}, ${esc(o.district)}, ${esc(o.state)} ${esc(o.pincode)}</dd>
      <dt>Escrow account</dt><dd>${e ? `${esc(e.bank_name)} · min ${num(e.min_deposit_pct, 0)}% · ${e.is_compliant ? '<span class="pill ok">Compliant</span>' : '<span class="pill bad">Non-compliant</span>'}` : '<span class="pill bad">None on record</span>'}</dd>
    </dl></div>
    <div><h3>Promoter</h3><dl class="kv">
      <dt>Name</dt><dd><a href="#/builder/${p.promoter_id}">${esc(p.name)}</a></dd><dt>Entity</dt><dd>${esc(p.entity_type)}</dd>
      <dt>CIN / LLPIN</dt><dd class="mono">${esc(p.cin_llpin || "—")}</dd><dt>Experience</dt><dd>${p.exp_years_total} yrs (${p.exp_years_post_rera} post-RERA)</dd>
      <dt>Address</dt><dd>${esc([p.street, p.city, p.pincode].filter(Boolean).join(", "))}</dd><dt>Phone</dt><dd>${esc(d.phones.join(", ") || "—")}</dd>
      <dt>Co-promoters</dt><dd>${d.copromoters.length ? d.copromoters.map((c) => `${esc(c.name)} (${num(c.share_pct, 0)}%)`).join(", ") : "—"}</dd>
    </dl>
    ${d.documents.length ? `<h3 style="margin-top:16px">Source documents</h3>${d.documents.map((x) => `<div class="small">${esc(x.filename)} <span class="muted">(${esc(x.doc_type)}, ${fdate(x.uploaded_on)})</span></div>`).join("")}` : ""}
    </div></div>`;
}

function tabApprovals(d) {
  return `<div class="table-wrap"><table><thead><tr><th>Approval</th><th>Authority</th><th>Mandatory</th><th>Status</th><th>Applied</th><th>Granted</th><th>Valid until</th></tr></thead><tbody>
    ${d.approvals.map((a) => { const expired = a.valid_until && new Date(a.valid_until) < new Date(); const st = a.status || "Not on record";
      const cls = st === "Granted" && !expired ? "ok" : st === "Not on record" && !a.is_mandatory ? "neutral" : "bad";
      return `<tr><td><b>${esc(a.name)}</b></td><td class="small">${esc(a.issuing_authority)}</td><td>${a.is_mandatory ? "Yes" : "No"}</td><td><span class="pill ${cls}">${esc(expired && st === "Granted" ? "Lapsed" : st)}</span></td><td>${fdate(a.applied_on)}</td><td>${fdate(a.granted_on)}</td><td>${fdate(a.valid_until)}</td></tr>`; }).join("")}
  </tbody></table></div>
  ${d.extensions.length ? `<h3 style="margin-top:18px">Registration extensions</h3><table><thead><tr><th>Granted</th><th>From</th><th>To</th><th>Reason</th></tr></thead><tbody>${d.extensions.map((e) => `<tr><td>${fdate(e.granted_on)}</td><td>${fdate(e.old_valid_upto)}</td><td>${fdate(e.new_valid_upto)}</td><td>${esc(e.reason)}</td></tr>`).join("")}</tbody></table>` : ""}`;
}

function tabProgress(d) {
  const recent = d.qpr.slice(-8).reverse();
  return `<div class="grid g2"><div><h3>Construction progress by quarter</h3><div class="chart-box"><canvas id="c-prog"></canvas></div></div>
    <div><h3>Work items (latest QPR)</h3>${d.work.map((w) => `<div class="comp" style="grid-template-columns:150px 1fr 46px"><div class="small">${esc(w.name)}</div><div class="bar"><div style="width:${w.pct_done}%"></div></div><div class="num small">${num(w.pct_done, 0)}%</div></div>`).join("")}</div></div>
    <h3 style="margin-top:18px">Recent quarterly progress reports</h3>
    <div class="table-wrap"><table><thead><tr><th>Quarter end</th><th>Due</th><th>Filed</th><th class="num">% done</th><th>Expected completion</th><th>Filing</th></tr></thead><tbody>
    ${recent.map((q) => `<tr><td>${fdate(q.quarter_end)}</td><td>${fdate(q.due_date)}</td><td>${fdate(q.filed_on)}</td><td class="num">${num(q.overall_pct_done, 1)}</td><td>${fdate(q.expected_completion)}</td><td>${q.is_late ? '<span class="pill bad">Late / missing</span>' : '<span class="pill ok">On time</span>'}</td></tr>`).join("")}
    </tbody></table></div>`;
}
function progressCharts(d) {
  const o = d.overview, start = new Date(o.start_date), end = new Date(o.promised_completion);
  chart("c-prog", { type: "line", data: { labels: d.qpr.map((q) => fdate(q.quarter_end)), datasets: [
    { label: "Reported % done", data: d.qpr.map((q) => q.overall_pct_done), borderColor: "#2f5bd3", backgroundColor: "rgba(47,91,211,.1)", fill: true, tension: .2 },
    { label: "Expected if on schedule", data: d.qpr.map((q) => Math.min(100, ((new Date(q.quarter_end) - start) / (end - start)) * 100)), borderColor: "#9aa3b2", borderDash: [5, 4], pointRadius: 0 },
  ] }, options: baseOpts({ plugins: { legend: { display: true, position: "bottom" } }, scales: { y: { min: 0, max: 100 } } }) });
}

function tabSales(d) {
  const f = d.finance;
  return `<div class="grid g2"><div><h3>Units booked or sold</h3><div class="chart-box"><canvas id="c-sales"></canvas></div></div>
    <div><h3>Latest inventory</h3><table><thead><tr><th>Unit type</th><th class="num">Carpet m²</th><th class="num">Sanctioned</th><th class="num">Booked</th><th class="num">Sold</th><th class="num">Unsold</th></tr></thead><tbody>
      ${d.inventory.map((i) => `<tr><td>${esc(i.unit_type)}</td><td class="num">${num(i.carpet_area_sqm, 0)}</td><td class="num">${i.sanctioned_units}</td><td class="num">${i.booked_units}</td><td class="num">${i.sold_units}</td><td class="num">${i.sanctioned_units - i.booked_units - i.sold_units}</td></tr>`).join("")}
    </tbody></table>
    ${f ? `<h3 style="margin-top:18px">Finances (quarter ending ${fdate(f.quarter_end)})</h3><dl class="kv">
      <dt>Estimated total cost</dt><dd>${crore(f.est_total_cost)}</dd><dt>Cost incurred</dt><dd>${crore(f.cost_incurred)}</dd>
      <dt>Withdrawn from escrow</dt><dd>${crore(f.amount_withdrawn)} <span class="muted small">(${num((100 * f.amount_withdrawn) / f.cost_incurred, 0)}% of cost)</span></dd>
      <dt>Receivables</dt><dd>${crore(f.receivables)}</dd><dt>Balance to complete</dt><dd>${crore(f.balance_to_complete)}</dd></dl>` : ""}
    </div></div>`;
}
function salesCharts(d) {
  chart("c-sales", { type: "bar", data: { labels: d.sales.map((s) => fdate(s.quarter_end)), datasets: [
    { type: "line", label: "% of units taken", data: d.sales.map((s) => s.pct_taken), borderColor: "#1f8a5b", yAxisID: "y1", tension: .2 },
    { label: "Units this quarter", data: d.sales.map((s) => s.units_this_quarter), backgroundColor: "#c9d6f7", borderRadius: 3 },
  ] }, options: baseOpts({ plugins: { legend: { display: true, position: "bottom" } }, scales: { y: { title: { display: true, text: "units" } }, y1: { position: "right", min: 0, max: 100, grid: { display: false } } } }) });
}

function tabComplaints(d) {
  if (!d.complaints.length) return '<div class="empty">No complaints on record.</div>';
  return `<div class="table-wrap"><table><thead><tr><th>No.</th><th>Filed</th><th>Category</th><th>Complaint</th><th>Status</th><th>Resolved</th></tr></thead><tbody>
    ${d.complaints.map((c) => `<tr><td class="mono small">${esc(c.complaint_no)}</td><td>${fdate(c.filed_on)}</td>
      <td>${c.category ? `${esc(c.category)} <span class="muted small">(w${c.severity_weight})</span>` : `<span class="pill neutral">Unclassified</span><br><button class="sm" data-classify="${c.complaint_id}" style="margin-top:4px">Classify with AI</button>`}</td>
      <td class="small" style="max-width:420px">${esc(c.description)}</td>
      <td><span class="pill ${["Open", "Hearing"].includes(c.status) ? "bad" : "ok"}">${esc(c.status)}</span>${c.outcome ? `<div class="small muted">${esc(c.outcome)}</div>` : ""}</td><td>${fdate(c.resolved_on)}</td></tr>`).join("")}
  </tbody></table></div>`;
}
function bindComplaintButtons() {
  document.querySelectorAll("[data-classify]").forEach((b) => (b.onclick = async () => {
    b.disabled = true; b.textContent = "Classifying…";
    try {
      const r = await post(`/complaints/${b.dataset.classify}/classify`);
      toast(`AI suggests "${r.category}" (${r.severity}, confidence ${num(r.confidence, 2)}). Review it in AI Workbench.`);
      b.textContent = "Sent for review";
      refreshBadges();
    } catch (e) { toast(e.message, true); b.disabled = false; b.textContent = "Classify with AI"; }
  }));
}

function tabLegal(d) {
  return `<div class="grid g2"><div><h3>Litigation (project or promoter)</h3>${d.litigation.length ? `<table><thead><tr><th>Case</th><th>Court</th><th>Filed</th><th>Status</th></tr></thead><tbody>${d.litigation.map((l) => `<tr><td class="mono small">${esc(l.case_no)}</td><td class="small">${esc(l.court)}</td><td>${fdate(l.filed_on)}</td><td><span class="pill ${["Pending", "Stayed"].includes(l.status) ? "bad" : "neutral"}">${esc(l.status)}</span></td></tr>`).join("")}</tbody></table>` : '<div class="empty">No cases on record.</div>'}</div>
    <div><h3>Borrowings</h3>${d.borrowings.length ? `<table><thead><tr><th>Lender</th><th class="num">Borrowed</th><th class="num">Outstanding</th></tr></thead><tbody>${d.borrowings.map((b) => `<tr><td>${esc(b.lender_name)}</td><td class="num">${crore(b.amount_borrowed)}</td><td class="num">${crore(b.outstanding_amount)}</td></tr>`).join("")}</tbody></table>` : '<div class="empty">No loans on record.</div>'}</div></div>`;
}

// ---------------------------------------------------------------- compare
async function comparePage(preset) {
  const all = await api("/projects?sort=name");
  const chosen = new Set((sessionStorage.getItem("cmp") || preset || "").split(",").filter(Boolean).map(Number));
  if (preset) chosen.add(Number(preset));
  $app.innerHTML = `<div class="page-head"><div><h1>Compare projects</h1><div class="muted">Pick 2 to 4 projects</div></div></div>
    <div class="grid" style="grid-template-columns:minmax(180px,240px) minmax(0,1fr)">
      <div class="card"><h2>Projects</h2>${all.map((p) => `<label class="check"><input type="checkbox" value="${p.project_id}" ${chosen.has(p.project_id) ? "checked" : ""}> ${esc(p.name)}</label>`).join("")}</div>
      <div id="cmp-out" class="stack"></div>
    </div>`;
  const load = async () => {
    const ids = [...document.querySelectorAll(".check input:checked")].map((i) => i.value).slice(0, 4);
    sessionStorage.setItem("cmp", ids.join(","));
    charts.splice(0).forEach((c) => c.destroy());
    const out = document.getElementById("cmp-out");
    if (ids.length < 2) { out.innerHTML = '<div class="card empty">Select at least two projects.</div>'; return; }
    const r = await api("/compare?ids=" + ids.join(","));
    const P = ids.map((id) => r.projects.find((p) => p.project_id == id)).filter(Boolean);
    const colors = ["#2f5bd3", "#c2412d", "#1f8a5b", "#b7791f"];
    const rows = [["Total score", (p) => `<b style="color:${scoreColor(p.total_score)}">${num(p.total_score)}</b> ${band(p.risk_band)}`],
      ...COMPONENTS.map((c) => [c[0].toUpperCase() + c.slice(1) + " score", (p) => num(p[c + "_score"], 0)]),
      ["Promoter", (p) => esc(p.promoter_name)], ["Location", (p) => `${esc(p.locality)}, ${esc(p.state)}`], ["Status", (p) => esc(p.status)],
      ["Promised completion", (p) => fdate(p.promised_completion)], ["Construction done", (p) => num(p.pct_done, 0) + "%"], ["Units taken", (p) => num(p.pct_taken, 0) + "%"],
      ["Open complaints", (p) => p.open_complaints], ["Registration extensions", (p) => p.extensions], ["Est. cost", (p) => crore(p.est_total_cost)],
      ["Red flags", (p) => `<span class="small mono">${esc((p.flags || "none").replaceAll(", ", "\n")).replaceAll("\n", "<br>")}</span>`]];
    out.innerHTML = `<div class="card"><div class="chart-box"><canvas id="c-radar"></canvas></div></div>
      <div class="card table-wrap"><table><thead><tr><th></th>${P.map((p, i) => `<th style="color:${colors[i]}"><a href="#/project/${p.project_id}">${esc(p.name)}</a></th>`).join("")}</tr></thead>
      <tbody>${rows.map(([l, f]) => `<tr><td class="muted">${l}</td>${P.map((p) => `<td>${f(p)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
      <div class="card"><h2>Score history</h2><div class="chart-box"><canvas id="c-cmp-hist"></canvas></div></div>`;
    chart("c-radar", { type: "radar", data: { labels: COMPONENTS.map((c) => c[0].toUpperCase() + c.slice(1)), datasets: P.map((p, i) => ({ label: p.name, data: COMPONENTS.map((c) => p[c + "_score"]), borderColor: colors[i], backgroundColor: colors[i] + "22" })) }, options: baseOpts({ plugins: { legend: { display: true, position: "bottom" } }, scales: { r: { min: 0, max: 100 } } }) });
    const dates = [...new Set(r.history.map((h) => h.computed_on.slice(0, 10)))].sort();
    chart("c-cmp-hist", { type: "line", data: { labels: dates.map(fdate), datasets: P.map((p, i) => ({ label: p.name, borderColor: colors[i], tension: .2, spanGaps: true,
      data: dates.map((dt) => r.history.find((h) => h.project_id === p.project_id && h.computed_on.startsWith(dt))?.total_score ?? null) })) },
      options: baseOpts({ plugins: { legend: { display: true, position: "bottom" } }, scales: { y: { min: 0, max: 100 } } }) });
  };
  document.querySelectorAll(".check input").forEach((i) => (i.onchange = load));
  load();
}

// ---------------------------------------------------------------- builders
async function builderList() {
  const b = await api("/builders");
  $app.innerHTML = `<div class="page-head"><div><h1>Builder track record</h1><div class="muted">Performance across every project of each promoter (view <code>v_builder_track_record</code>)</div></div></div>
    <div class="card"><div class="chart-box sm" style="margin-bottom:16px"><canvas id="c-b"></canvas></div><div class="table-wrap"><table><thead><tr><th class="num">Rank</th><th>Promoter</th><th class="num">Projects</th><th class="num">Completed</th><th class="num">Overdue</th><th class="num">Troubled</th><th class="num">Complaints</th><th class="num">Extensions</th><th class="num">Pending cases</th><th class="num">Avg score</th></tr></thead><tbody>
    ${b.map((x) => `<tr class="click" onclick="location.hash='#/builder/${x.promoter_id}'"><td class="num">${x.score_rank}</td><td><b>${esc(x.name)}</b><div class="small muted">${esc(x.entity_type)} · ${x.exp_years_total} yrs</div></td><td class="num">${x.total_projects}</td><td class="num">${x.completed_projects}</td><td class="num">${x.overdue_projects}</td><td class="num">${x.troubled_projects}</td><td class="num">${x.total_complaints}</td><td class="num">${x.total_extensions}</td><td class="num">${x.pending_cases}</td><td class="num"><b style="color:${scoreColor(x.avg_health_score)}">${num(x.avg_health_score)}</b></td></tr>`).join("")}
    </tbody></table></div></div>`;
  chart("c-b", { type: "bar", data: { labels: b.map((x) => x.name), datasets: [{ data: b.map((x) => x.avg_health_score), backgroundColor: b.map((x) => scoreColor(x.avg_health_score)), borderRadius: 4 }] }, options: baseOpts({ scales: { y: { min: 0, max: 100 } } }) });
}

async function builderDetail(id) {
  const d = await api(`/builders/${id}`);
  const r = d.record, p = d.promoter;
  $app.innerHTML = `<div class="page-head"><div><a href="#/builders" class="small">← Builders</a><h1>${esc(p.name)}</h1><div class="muted">${esc(p.entity_type)} · <span class="mono">${esc(p.cin_llpin || "")}</span> · ${p.exp_years_total} years (${p.exp_years_post_rera} post-RERA)</div></div></div>
    <div class="grid g5">${[["Rank", `#${r.score_rank}`], ["Average score", num(r.avg_health_score)], ["Projects", r.total_projects], ["Overdue", r.overdue_projects], ["Pending cases", r.pending_cases]].map(([l, v]) => `<div class="card stat"><div class="label">${l}</div><div class="value">${esc(v)}</div></div>`).join("")}</div>
    <div class="grid g2" style="margin-top:16px"><div class="card"><h2>Average score over time</h2><div class="chart-box sm"><canvas id="c-bh"></canvas></div></div>
      <div class="card"><h2>Litigation</h2>${d.litigation.length ? d.litigation.map((l) => `<div class="flag ${["Pending", "Stayed"].includes(l.status) ? "High" : "Low"}"><div class="t">${esc(l.case_no)}</div><div class="small">${esc(l.court)} · filed ${fdate(l.filed_on)} · ${esc(l.status)}</div></div>`).join("") : '<div class="empty">No cases on record.</div>'}</div></div>
    <div class="card" style="margin-top:16px"><h2>Projects</h2>${projectTable(d.projects)}</div>`;
  chart("c-bh", { type: "line", data: { labels: d.history.map((h) => fdate(h.quarter)), datasets: [{ data: d.history.map((h) => h.avg_score), borderColor: "#2f5bd3", tension: .25 }] }, options: baseOpts({ scales: { y: { min: 0, max: 100 } } }) });
}

// ---------------------------------------------------------------- AI workbench
async function aiWorkbench() {
  const [projects, queue, runs] = await Promise.all([api("/projects?sort=name"), api("/review?status=open"), api("/ai/runs")]);
  $app.innerHTML = `<div class="page-head"><div><h1>AI Workbench</h1><div class="muted">AI output is staged, validated and reviewed before it becomes verified data</div></div></div>
    <div class="grid g2">
      <div class="card"><h2>1 · Upload a project document</h2>
        <p class="small muted">Registration certificate, QPR or approval letter (PDF with text, or .txt). Fields are extracted with source quotes and confidence.</p>
        <div class="stack"><input type="file" id="doc-file" accept=".pdf,.txt,.md">
          <div class="row"><label class="field">Document type<select id="doc-type"><option>Registration</option><option>QPR</option><option>Approval</option><option>Brochure</option><option>Other</option></select></label>
          <label class="field" style="flex:1">Link to project (optional)<select id="doc-project"><option value="">Auto-detect from RERA number</option>${projects.map((p) => `<option value="${p.project_id}">${esc(p.name)}</option>`).join("")}</select></label></div>
          <button class="primary" id="b-upload">Extract fields</button></div></div>
      <div class="card"><h2>2 · File a complaint</h2>
        <p class="small muted">The complaint is stored, then AI suggests a category and severity for a reviewer to confirm.</p>
        <div class="stack"><select id="c-project">${projects.map((p) => `<option value="${p.project_id}">${esc(p.name)}</option>`).join("")}</select>
          <textarea id="c-text" placeholder="Describe the issue (at least 20 characters)"></textarea>
          <button class="primary" id="b-complaint">Submit and classify</button></div></div>
    </div>
    <div class="card" style="margin-top:16px"><div class="row between"><h2>3 · Review queue (${queue.filter((q) => q.review_status === "pending").length} pending)</h2><span class="small muted">Approve, correct or reject each value, then promote the run into verified tables.</span></div><div id="queue">${queueHtml(queue)}</div></div>
    <div class="card" style="margin-top:16px"><h2>AI processing audit log</h2><div class="table-wrap"><table><thead><tr><th>Run</th><th>Task</th><th>Model</th><th>Status</th><th>Started</th><th>Project</th><th class="num">Fields</th><th class="num">Pending</th></tr></thead><tbody>
      ${runs.map((r) => `<tr><td>#${r.run_id}</td><td>${esc(r.task)}</td><td class="mono small">${esc(r.model_name)}</td><td><span class="pill ${r.status === "succeeded" ? "ok" : r.status === "failed" ? "bad" : "neutral"}">${esc(r.status)}</span>${r.error_message ? `<div class="small muted">${esc(r.error_message)}</div>` : ""}</td><td class="small">${new Date(r.started_at).toLocaleString("en-IN")}</td><td>${esc(r.project_name || "—")}</td><td class="num">${r.fields}</td><td class="num">${r.pending}</td></tr>`).join("") || '<tr><td colspan="8" class="empty">No AI runs yet.</td></tr>'}
    </tbody></table></div></div>`;

  document.getElementById("b-upload").onclick = async (e) => {
    const f = document.getElementById("doc-file").files[0];
    if (!f) return toast("Choose a file first", true);
    const fd = new FormData();
    fd.append("file", f); fd.append("doc_type", val("doc-type"));
    if (val("doc-project")) fd.append("project_id", val("doc-project"));
    e.target.disabled = true; e.target.textContent = "Extracting…";
    try {
      const r = await api("/documents", { method: "POST", body: fd });
      toast(`Extracted ${r.staged_fields} fields with ${r.model}${r.matched_project_id ? " (matched an existing project)" : ""}`);
      render();
    } catch (err) { toast(err.message, true); e.target.disabled = false; e.target.textContent = "Extract fields"; }
  };
  document.getElementById("b-complaint").onclick = async (e) => {
    e.target.disabled = true;
    try {
      const r = await post("/complaints", { project_id: +val("c-project"), description: val("c-text") });
      toast(`Complaint ${r.complaint_no} filed. AI suggests: ${r.classification.category || r.classification.error}`);
      render();
    } catch (err) { toast(err.message, true); e.target.disabled = false; }
  };
  bindQueue();
}

function queueHtml(rows) {
  if (!rows.length) return '<div class="empty">Nothing waiting for review.</div>';
  const runs = {};
  rows.forEach((r) => (runs[r.run_id] ||= []).push(r));
  return Object.entries(runs).sort((a, b) => b[0] - a[0]).map(([run, items]) => {
    const h = items[0];
    const title = h.task === "classify_complaint" ? `Complaint ${esc(h.complaint_no)} — ${esc(h.project_name || "")}` : `${esc(h.filename || "Document")} <span class="muted">(${esc(h.doc_type || "")})</span> — ${h.project_name ? esc(h.project_name) : "<i>new project</i>"}`;
    return `<div style="border:1px solid var(--line);border-radius:8px;padding:12px;margin-bottom:12px">
      <div class="row between"><div><b>Run #${run}</b> · ${title} <span class="mono small muted">${esc(h.model_name)}</span></div>
        <div class="row"><button class="sm" data-confident="${run}">Approve confident & valid</button><button class="sm primary" data-promote="${run}">Promote approved to database</button></div></div>
      ${h.complaint_text ? `<div class="snippet" style="margin:8px 0">"${esc(h.complaint_text)}"</div>` : ""}
      <div class="table-wrap"><table><thead><tr><th>Target</th><th>Field</th><th>Extracted value</th><th class="num">Conf.</th><th>Evidence / validation</th><th></th></tr></thead><tbody>
      ${items.map((r) => `<tr><td class="small">${esc(r.target_entity)}</td><td class="mono small">${esc(r.field_name)}</td>
        <td><input value="${esc(r.extracted_value)}" data-val="${r.staging_id}" style="width:100%;min-width:160px" ${r.review_status === "pending" ? "" : "disabled"}></td>
        <td class="num"><span class="pill ${r.confidence >= 0.7 ? "ok" : "Medium"}">${num(r.confidence, 2)}</span></td>
        <td class="small">${r.source_snippet ? `<div class="snippet">"${esc(r.source_snippet)}"</div>` : ""}${r.validation_note ? `<div style="color:var(--high)">⚠ ${esc(r.validation_note)}</div>` : ""}</td>
        <td>${r.review_status === "pending" ? `<div class="row" style="flex-wrap:nowrap"><button class="sm" data-approve="${r.staging_id}">✓</button><button class="sm danger" data-reject="${r.staging_id}">✕</button></div>` : `<span class="pill ${r.review_status === "approved" ? "ok" : "bad"}">${esc(r.review_status)}</span>`}</td></tr>`).join("")}
      </tbody></table></div></div>`;
  }).join("");
}

function bindQueue() {
  const act = async (sid, action) => {
    const v = document.querySelector(`[data-val="${sid}"]`).value;
    try { await post(`/review/${sid}`, { action, value: v, reviewer_id: REVIEWER_ID }); render(); } catch (e) { toast(e.message, true); }
  };
  document.querySelectorAll("[data-approve]").forEach((b) => (b.onclick = () => act(b.dataset.approve, "approve")));
  document.querySelectorAll("[data-reject]").forEach((b) => (b.onclick = () => act(b.dataset.reject, "reject")));
  document.querySelectorAll("[data-confident]").forEach((b) => (b.onclick = async () => {
    const r = await post(`/review/runs/${b.dataset.confident}/approve-confident?reviewer_id=${REVIEWER_ID}`);
    toast(`${r.approved} high-confidence, validated field(s) approved`); render();
  }));
  document.querySelectorAll("[data-promote]").forEach((b) => (b.onclick = async () => {
    try {
      const r = await post(`/review/runs/${b.dataset.promote}/promote?reviewer_id=${REVIEWER_ID}`);
      toast(`Promoted: ${r.changes.join("; ")}. Project re-scored.`);
      render();
    } catch (e) { toast(e.message, true); }
  }));
}

// ---------------------------------------------------------------- watchlist
async function watchPage() {
  const [w, n] = await Promise.all([api(`/users/${USER_ID}/watchlist`), api(`/users/${USER_ID}/notifications`)]);
  $app.innerHTML = `<div class="page-head"><div><h1>Watchlist</h1><div class="muted">Signed in as Demo Buyer. A trigger notifies you when a watched project's score moves by 5+ points or changes risk band.</div></div></div>
    <div class="grid g2"><div class="card"><h2>Watched projects</h2>${projectTable(w, true)}</div>
    <div class="card"><div class="row between"><h2>Notifications</h2>${n.some((x) => !x.is_read) ? '<button class="sm" id="b-read">Mark all read</button>' : ""}</div>
      ${n.length ? n.map((x) => `<div class="flag ${x.is_read ? "Low" : "High"}"><div class="small"><a href="#/project/${x.project_id}">${esc(x.message)}</a></div><div class="small muted">${new Date(x.created_on).toLocaleString("en-IN")}</div></div>`).join("") : '<div class="empty">No notifications yet.</div>'}</div></div>`;
  const b = document.getElementById("b-read");
  if (b) b.onclick = async () => { await post(`/users/${USER_ID}/notifications/read`); render(); };
}

// ---------------------------------------------------------------- SQL explorer
async function sqlPage() {
  const qs = await api("/sql");
  $app.innerHTML = `<div class="page-head"><div><h1>SQL Explorer</h1><div class="muted">Predefined read-only queries that show the DBMS features used</div></div></div>
    <div class="grid" style="grid-template-columns:minmax(200px,280px) minmax(0,1fr)"><div class="card">${qs.map((q, i) => `<div class="click" data-q="${q.key}" style="padding:9px 10px;border-radius:8px;cursor:pointer;${i ? "" : "background:var(--accent-soft)"}"><div><b>${esc(q.title)}</b></div><div class="small muted">${esc(q.feature)}</div></div>`).join("")}</div>
    <div class="stack"><div class="card"><pre class="sql" id="sql-text"></pre></div><div class="card" id="sql-out"></div></div></div>`;
  const show = async (key) => {
    document.querySelectorAll("[data-q]").forEach((el) => (el.style.background = el.dataset.q === key ? "var(--accent-soft)" : ""));
    document.getElementById("sql-text").textContent = qs.find((q) => q.key === key).sql;
    const r = await api("/sql/" + key);
    document.getElementById("sql-out").innerHTML = `<div class="small muted" style="margin-bottom:8px">${r.rows.length} row(s)</div><div class="table-wrap"><table><thead><tr>${r.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${r.rows.map((row) => `<tr>${r.columns.map((c) => `<td class="small">${esc(row[c])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  };
  document.querySelectorAll("[data-q]").forEach((el) => (el.onclick = () => show(el.dataset.q)));
  show(qs[0].key);
}

// ---------------------------------------------------------------- scoring model
async function scoringPage() {
  const models = await api("/score-models");
  $app.innerHTML = `<div class="page-head"><div><h1>Scoring model</h1><div class="muted">Weights are stored as data (<code>score_model</code>, <code>score_weight</code>). Switching models re-scores every project.</div></div></div>
    <div class="grid g2">${models.map((m) => `<div class="card"><div class="row between"><h2>${esc(m.version)} ${m.is_active ? '<span class="pill ok">Active</span>' : ""}</h2>${m.is_active ? "" : `<button class="sm primary" data-act="${m.model_id}">Activate & re-score</button>`}</div>
      <p class="small muted">${esc(m.description || "")}</p>
      ${COMPONENTS.map((c) => `<div class="comp" style="grid-template-columns:90px 1fr 50px"><div style="text-transform:capitalize">${c}</div><div class="bar"><div style="width:${m.weights[c] * 100}%"></div></div><div class="num">${num(m.weights[c] * 100, 0)}%</div></div>`).join("")}</div>`).join("")}</div>
    <div class="card" style="margin-top:16px"><h2>Rules used by <code>compute_health_score()</code></h2><div class="table-wrap"><table><thead><tr><th>Component</th><th>Rule (0–100)</th></tr></thead><tbody>
      <tr><td>Approval</td><td>Share of mandatory approvals granted and still valid</td></tr>
      <tr><td>Delay</td><td>100 − 1.5 × (expected % − reported %), −10 per registration extension, −5 per late QPR in last 4, −25 if promised date has passed</td></tr>
      <tr><td>Sales</td><td>(booked + sold) ÷ sanctioned units, against a target of max(30%, 90% × time elapsed)</td></tr>
      <tr><td>Complaint</td><td>100 − 4 × (unresolved severity weight + 0.3 × resolved weight) per 100 units</td></tr>
      <tr><td>Builder</td><td>Average latest score of promoter's other projects (70 if none) + post-RERA experience (max 10) − 10 per pending case − 20 if escrow non-compliant</td></tr>
      <tr><td><b>Risk band</b></td><td>Low ≥ 75 · Moderate ≥ 50 · High &lt; 50</td></tr></tbody></table></div></div>`;
  document.querySelectorAll("[data-act]").forEach((b) => (b.onclick = async () => {
    b.disabled = true;
    const r = await post(`/score-models/${b.dataset.act}/activate`);
    toast(`Model activated; ${r.rescored_projects} projects re-scored`);
    render();
  }));
}

render();
