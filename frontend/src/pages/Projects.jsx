import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { date, num, pct, qs, useApi } from "../api.js";
import { Band, Empty, ErrorNote, Loading, Pager, Status } from "../components.jsx";

const LIMIT = 25;
const STATUSES = ["Ongoing", "Completed", "Lapsed", "Withdrawn", "Revoked", "Transferred"];

export default function Projects() {
  const [params, setParams] = useSearchParams();
  const f = Object.fromEntries(["q", "district", "status", "band", "ml_band", "sort", "scored", "offset"]
    .map((k) => [k, params.get(k) || ""]));
  const [q, setQ] = useState(f.q);
  useEffect(() => { setQ(f.q); }, [f.q]);
  const districts = useApi("/districts");
  const res = useApi(`/projects?${qs({ ...f, sort: f.sort || "score_asc", limit: LIMIT })}`);

  const set = (k, v) => {
    const next = new URLSearchParams(params);
    v ? next.set(k, v) : next.delete(k);
    if (k !== "offset") next.delete("offset");
    setParams(next);
  };

  return (
    <>
      <h1>Projects</h1>
      <p className="lede">
        Every project registered with K-RERA. Projects with full portal details carry a health score; all of them
        carry an ML estimate from similar past projects.
      </p>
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
        <label>Status
          <select value={f.status} onChange={(e) => set("status", e.target.value)}>
            <option value="">Any status</option>
            {STATUSES.map((s) => <option key={s}>{s}</option>)}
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
          <select value={f.sort || "score_asc"} onChange={(e) => set("sort", e.target.value)}>
            <option value="score_asc">Riskiest score first</option>
            <option value="score_desc">Safest score first</option>
            <option value="ml_desc">Highest ML estimate first</option>
            <option value="completion">Latest promised completion</option>
            <option value="name">Name</option>
          </select>
        </label>
        <label style={{ flexDirection: "row", display: "flex", gap: ".4rem", alignItems: "center" }}>
          <input type="checkbox" checked={!!f.scored} onChange={(e) => set("scored", e.target.checked ? "true" : "")} />
          Scored only
        </label>
        <button className="btn">Search</button>
      </form>

      {res.loading && <Loading what="Finding projects" />}
      {res.error && <ErrorNote error={res.error} retry={res.reload} />}
      {res.data && (res.data.rows.length === 0 ? (
        <Empty>No project matches these filters. Clear a filter or search for a builder name instead.</Empty>
      ) : (
        <>
          <p className="muted">{num(res.data.total)} projects</p>
          <div className="table-wrap">
            <table>
              <thead>
                <tr><th>Project</th><th>Location</th><th>Status</th><th>Promised by</th>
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
    </>
  );
}
