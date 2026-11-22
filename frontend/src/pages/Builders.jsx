import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { num, qs, useApi } from "../api.js";
import { Empty, ErrorNote, Loading, Pager } from "../components.jsx";

const LIMIT = 25;

export default function Builders() {
  const [params, setParams] = useSearchParams();
  const f = { q: params.get("q") || "", sort: params.get("sort") || "projects", offset: params.get("offset") || "" };
  const [q, setQ] = useState(f.q);
  useEffect(() => { setQ(f.q); }, [f.q]);
  const res = useApi(`/builders?${qs({ ...f, limit: LIMIT })}`);
  const set = (k, v) => {
    const next = new URLSearchParams(params);
    v ? next.set(k, v) : next.delete(k);
    if (k !== "offset") next.delete("offset");
    setParams(next);
  };
  return (
    <>
      <h1>Builders</h1>
      <p className="lede">Each builder's full record across its K-RERA projects: completions, withdrawals, delays and complaints.</p>
      <form className="filters" role="search" onSubmit={(e) => { e.preventDefault(); set("q", q.trim()); }}>
        <label>Search
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Builder name" />
        </label>
        <label>Sort
          <select value={f.sort} onChange={(e) => set("sort", e.target.value)}>
            <option value="projects">Most projects</option>
            <option value="complaints">Most complaints</option>
            <option value="troubled">Most withdrawn or lapsed projects</option>
            <option value="score">Best average score</option>
            <option value="name">Name</option>
          </select>
        </label>
        <button className="btn">Search</button>
      </form>
      {res.loading && <Loading />}
      {res.error && <ErrorNote error={res.error} retry={res.reload} />}
      {res.data && (res.data.rows.length === 0 ? <Empty>No builder matches that name.</Empty> : (
        <>
          <p className="muted">{num(res.data.total)} builders</p>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Builder</th><th className="num">Projects</th><th className="num">Completed</th>
                <th className="num">Withdrawn or lapsed</th><th className="num">Past deadline</th>
                <th className="num">Complaints</th><th className="num">Avg score</th></tr></thead>
              <tbody>{res.data.rows.map((b) => (
                <tr key={b.promoter_id}>
                  <td><Link to={`/builders/${b.promoter_id}`}>{b.name}</Link><span className="cell-sub">{b.entity_type || ""}</span></td>
                  <td className="num">{b.total_projects}</td><td className="num">{b.completed_projects}</td>
                  <td className="num">{b.troubled_projects}</td><td className="num">{b.overdue_projects}</td>
                  <td className="num">{b.total_complaints}</td><td className="num">{b.avg_health_score ?? "—"}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          <Pager total={res.data.total} limit={LIMIT} offset={Number(f.offset || 0)} onChange={(o) => set("offset", String(o))} />
        </>
      ))}
    </>
  );
}
