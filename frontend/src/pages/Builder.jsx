import { Link, useParams } from "react-router-dom";
import { date, num, pct, useApi } from "../api.js";
import { Band, ErrorNote, Loading, Status } from "../components.jsx";

export default function Builder() {
  const { id } = useParams();
  const res = useApi(`/builders/${id}`);
  if (res.loading) return <Loading />;
  if (res.error) return <ErrorNote error={res.error} retry={res.reload} />;
  const { record: r, promoter: p, projects, complaints_by_category: cats } = res.data;
  return (
    <>
      <p className="muted" style={{ margin: 0 }}><Link to="/builders">Builders</Link></p>
      <h1>{p.name}</h1>
      <p className="lede">
        {r.total_projects} project{r.total_projects === 1 ? "" : "s"} on K-RERA: {r.completed_projects} completed,{" "}
        {r.troubled_projects} withdrawn or lapsed, {r.overdue_projects} past their promised date.{" "}
        {r.total_complaints} complaint{r.total_complaints === 1 ? "" : "s"} against its projects.
      </p>
      <dl className="kv">
        <dt>Type</dt><dd>{p.entity_type || "—"}</dd>
        <dt>PAN</dt><dd>{p.pan || "not published"}</dd>
        <dt>Company / firm no.</dt><dd>{p.cin_llpin || "—"}</dd>
        <dt>Address</dt><dd>{[p.street, p.city, p.pincode].filter(Boolean).join(", ") || "—"}</dd>
        <dt>Registration extensions</dt><dd>{r.total_extensions}</dd>
      </dl>

      <h2>Projects</h2>
      <div className="table-wrap">
        <table>
          <thead><tr><th>Project</th><th>Status</th><th>Promised by</th><th className="num">Score</th><th>ML estimate</th><th className="num">Open complaints</th></tr></thead>
          <tbody>{projects.map((x) => (
            <tr key={x.project_id}>
              <td><Link to={`/projects/${x.project_id}`}>{x.name}</Link><span className="cell-sub">{x.taluk}, {x.district}</span></td>
              <td><Status status={x.status} /></td>
              <td>{date(x.promised_completion)}</td>
              <td className="num">{x.total_score != null ? <>{Math.round(x.total_score)} <Band band={x.risk_band} /></> : <span className="muted">not scored</span>}</td>
              <td><Band band={x.ml_band} kind="ml" /> <span className="muted">{pct(x.ml_probability)}</span></td>
              <td className="num">{x.open_complaints}</td>
            </tr>
          ))}</tbody>
        </table>
      </div>

      <h2>Complaints by topic</h2>
      {cats.length ? (
        <div className="table-wrap" style={{ maxWidth: "36rem" }}>
          <table>
            <thead><tr><th>Topic</th><th className="num">Complaints</th><th className="num">Still open</th></tr></thead>
            <tbody>{cats.map((c) => <tr key={c.category}><td>{c.category}</td><td className="num">{num(c.n)}</td><td className="num">{num(c.open)}</td></tr>)}</tbody>
          </table>
        </div>
      ) : <p className="muted">No complaints against this builder are on record.</p>}
    </>
  );
}
