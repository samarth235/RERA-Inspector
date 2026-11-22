import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { date, inr, num, pct, qs, useApi } from "../api.js";
import { Band, Empty, ErrorNote, Loading, Status } from "../components.jsx";

const ROWS = [
  ["Status", (p) => <Status status={p.status} />],
  ["Builder", (p) => <Link to={`/builders/${p.promoter_id}`}>{p.promoter_name}</Link>],
  ["Location", (p) => `${p.taluk}, ${p.district}`],
  ["Health score", (p) => (p.total_score != null ? <>{Math.round(p.total_score)} <Band band={p.risk_band} /></> : "not scored")],
  ["ML estimate", (p) => <><Band band={p.ml_band} kind="ml" /> {pct(p.ml_probability)}</>],
  ["Approvals", (p) => p.approval_score ?? "—"],
  ["Delay", (p) => p.delay_score ?? "—"],
  ["Sales", (p) => p.sales_score ?? "—"],
  ["Complaints", (p) => p.complaint_score ?? "—"],
  ["Builder record", (p) => p.builder_score ?? "—"],
  ["Promised completion", (p) => date(p.promised_completion)],
  ["Valid until", (p) => date(p.reg_valid_upto)],
  ["Extensions", (p) => p.extensions],
  ["Construction done", (p) => (p.pct_done != null ? `${num(p.pct_done)}%` : "—")],
  ["Units booked", (p) => (p.pct_taken != null ? `${num(p.pct_taken)}%` : "—")],
  ["Collected from buyers", (p) => inr(p.amount_collected)],
  ["Withdrawn", (p) => inr(p.amount_withdrawn)],
  ["Complaints on record", (p) => p.complaints],
  ["Red flags", (p) => p.flags || "none"],
];

export default function Compare() {
  const [params, setParams] = useSearchParams();
  const ids = (params.get("ids") || "").split(",").filter(Boolean);
  const [q, setQ] = useState("");
  const search = useApi(q.trim().length >= 3 ? `/projects?${qs({ q: q.trim(), limit: 8 })}` : null);
  const res = useApi(ids.length >= 2 ? `/compare?ids=${ids.join(",")}` : null);
  const setIds = (next) => setParams(next.length ? { ids: next.join(",") } : {});

  return (
    <>
      <h1>Compare projects</h1>
      <p className="lede">Put up to four projects side by side.</p>
      <div className="filters">
        <label>Add a project
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Type at least 3 letters" />
        </label>
      </div>
      {search.data?.rows?.length > 0 && (
        <ul>
          {search.data.rows.filter((p) => !ids.includes(String(p.project_id))).map((p) => (
            <li key={p.project_id}>
              <button className="btn-quiet" disabled={ids.length >= 4}
                      onClick={() => { setIds([...ids, String(p.project_id)]); setQ(""); }}>
                Add {p.name}
              </button> <span className="muted">{p.promoter_name}, {p.taluk}</span>
            </li>
          ))}
        </ul>
      )}
      {ids.length < 2 && <Empty>Add {2 - ids.length} more project{ids.length === 1 ? "" : "s"} to compare.</Empty>}
      {res.loading && <Loading />}
      {res.error && <ErrorNote error={res.error} />}
      {res.data && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th />{res.data.projects.map((p) => (
                <th key={p.project_id}>
                  <Link to={`/projects/${p.project_id}`}>{p.name}</Link>{" "}
                  <button className="btn-quiet" aria-label={`Remove ${p.name}`}
                          onClick={() => setIds(ids.filter((i) => i !== String(p.project_id)))}>Remove</button>
                </th>
              ))}</tr>
            </thead>
            <tbody>{ROWS.map(([label, f]) => (
              <tr key={label}><th scope="row">{label}</th>{res.data.projects.map((p) => <td key={p.project_id}>{f(p)}</td>)}</tr>
            ))}</tbody>
          </table>
        </div>
      )}
    </>
  );
}
