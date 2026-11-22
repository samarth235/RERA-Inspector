import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { date, num, pct, qs, useApi } from "../api.js";
import { Band, Empty, ErrorNote, Loading, Pager, Status } from "../components.jsx";

const LIMIT = 25;
// status tabs: key in the URL, the statuses it covers, and what it means for a buyer
const TABS = [
  { key: "ongoing", label: "Ongoing", statuses: ["Ongoing"], note: "Registration valid and not yet completed: the projects you can still buy into." },
  { key: "completed", label: "Completed", statuses: ["Completed"], note: "The builder has applied to K-RERA for completion." },
  { key: "lapsed", label: "Past deadline", statuses: ["Lapsed"], note: "Registration validity has run out and the builder never applied for completion." },
  { key: "withdrawn", label: "Withdrawn or revoked", statuses: ["Withdrawn", "Revoked"], note: "Registration pulled by the authority or withdrawn by the builder." },
  { key: "transferred", label: "Transferred", statuses: ["Transferred"], note: "Handed over to another builder." },
  { key: "all", label: "All", statuses: [], note: "Every project registered with K-RERA." },
];

export default function Projects() {
  const [params, setParams] = useSearchParams();
  const f = Object.fromEntries(["q", "district", "band", "ml_band", "sort", "scored", "offset"]
    .map((k) => [k, params.get(k) || ""]));
  const tab = TABS.find((t) => t.key === params.get("tab")) || TABS[0];
  const [q, setQ] = useState(f.q);
  useEffect(() => { setQ(f.q); }, [f.q]);
  const districts = useApi("/districts");
  const shared = { q: f.q, district: f.district, band: f.band, ml_band: f.ml_band, scored: f.scored };
  const counts = useApi(`/projects/status-counts?${qs(shared)}`);
  const res = useApi(`/projects?${qs({ ...shared, status: tab.statuses.join(","), sort: f.sort || "newest",
                                      offset: f.offset, limit: LIMIT })}`);

  const set = (k, v) => {
    const next = new URLSearchParams(params);
    v ? next.set(k, v) : next.delete(k);
    if (k !== "offset") next.delete("offset");
    setParams(next);
  };
  const count = (t) => (counts.data || [])
    .filter((c) => !t.statuses.length || t.statuses.includes(c.status)).reduce((s, c) => s + Number(c.n), 0);

  // arrow keys move between tabs (WAI-ARIA tabs pattern)
  const tabRefs = useRef([]);
  const onTabKey = (e, i) => {
    const d = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!d) return;
    const j = (i + d + TABS.length) % TABS.length;
    set("tab", TABS[j].key);
    tabRefs.current[j]?.focus();
  };

  return (
    <>
      <h1>Projects</h1>
      <p className="lede">
        Every project registered with K-RERA. Projects with full portal details carry a health score; all of them
        carry an ML estimate from similar past projects.
      </p>

      <div className="tabs" role="tablist" aria-label="Project status">
        {TABS.map((t, i) => (
          <button key={t.key} role="tab" id={`tab-${t.key}`} aria-selected={t.key === tab.key}
                  aria-controls="projects-panel" tabIndex={t.key === tab.key ? 0 : -1}
                  ref={(el) => { tabRefs.current[i] = el; }}
                  onClick={() => set("tab", t.key)} onKeyDown={(e) => onTabKey(e, i)}>
            {t.label}{counts.data && <span className="tab-count">{num(count(t))}</span>}
          </button>
        ))}
      </div>

      <div id="projects-panel" role="tabpanel" aria-labelledby={`tab-${tab.key}`}>
        <p className="muted tab-note">{tab.note}</p>
        <form className="filters" role="search" onSubmit={(e) => { e.preventDefault(); set("q", q.trim()); }}>
          <label>Search
            <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Project, builder, RERA no., taluk" />
          </label>
          <label>District
            <select value={f.district} onChange={(e) => set("district", e.target.value)}>
              <option value="">All districts</option>
              {(districts.data || []).map((d) => <option key={d.district} value={d.district}>{d.district}</option>)}
            </select>
          </label>
          <label>Health score
            <select value={f.band} onChange={(e) => set("band", e.target.value)}>
              <option value="">Any</option><option>High</option><option>Moderate</option><option>Low</option>
            </select>
          </label>
          <label>ML estimate
            <select value={f.ml_band} onChange={(e) => set("ml_band", e.target.value)}>
              <option value="">Any</option><option>High</option><option>Moderate</option><option>Low</option>
            </select>
          </label>
          <label>Sort
            <select value={f.sort || "newest"} onChange={(e) => set("sort", e.target.value)}>
              <option value="newest">Newest registration first</option>
              <option value="score_asc">Riskiest score first</option>
              <option value="score_desc">Safest score first</option>
              <option value="ml_desc">Highest ML estimate first</option>
              <option value="completion">Latest promised completion</option>
              <option value="oldest">Oldest registration first</option>
              <option value="name">Name</option>
            </select>
          </label>
          <label className="check">
            <input type="checkbox" checked={!!f.scored} onChange={(e) => set("scored", e.target.checked ? "true" : "")} />
            Scored only
          </label>
          <button className="btn">Search</button>
        </form>

        {res.loading && <Loading what="Finding projects" />}
        {res.error && <ErrorNote error={res.error} retry={res.reload} />}
        {res.data && (res.data.rows.length === 0 ? (
          <Empty>No {tab.key === "all" ? "" : tab.label.toLowerCase() + " "}project matches these filters. Clear a filter or try another tab.</Empty>
        ) : (
          <>
            <p className="muted">{num(res.data.total)} projects</p>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Project</th><th>Location</th><th>Status</th><th>Registered</th><th>Promised by</th>
                    <th className="num">Score</th><th>ML estimate</th><th className="num">Open complaints</th></tr>
                </thead>
                <tbody>
                  {res.data.rows.map((p) => (
                    <tr key={p.project_id}>
                      <td>
                        <Link to={`/projects/${p.project_id}`}>{p.name}</Link>
                        <span className="cell-sub">{p.promoter_name}</span>
                      </td>
                      <td>{p.taluk}<span className="cell-sub">{p.district}</span></td>
                      <td><Status status={p.status} /></td>
                      <td>{date(p.approved_on)}</td>
                      <td>{date(p.promised_completion)}</td>
                      <td className="num">{p.total_score != null ? <>{Math.round(p.total_score)} <Band band={p.risk_band} /></> : <span className="muted">not scored</span>}</td>
                      <td><Band band={p.ml_band} kind="ml" /> <span className="muted">{pct(p.ml_probability)}</span></td>
                      <td className="num">{p.open_complaints}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager total={res.data.total} limit={LIMIT} offset={Number(f.offset || 0)}
                   onChange={(o) => set("offset", String(o))} />
          </>
        ))}
      </div>
    </>
  );
}
