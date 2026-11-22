import { useState } from "react";
import { Link } from "react-router-dom";
import { api, num, qs, useApi } from "../api.js";
import { Empty, ErrorNote, Loading } from "../components.jsx";

export default function Review({ onChange }) {
  const [status, setStatus] = useState("pending");
  const res = useApi(`/review?${qs({ status, limit: 100 })}`);
  const cats = useApi("/complaint-categories");
  const [msg, setMsg] = useState(null);

  const act = async (row, action, value) => {
    try {
      await api(`/review/${row.staging_id}`, { method: "POST", body: { action, value } });
      setMsg(action === "approve" ? `Saved: ${value ?? row.extracted_value}` : "Rejected");
      res.reload(); onChange?.();
    } catch (e) { setMsg(e.message); }
  };

  return (
    <>
      <h1>Review queue</h1>
      <p className="lede">
        AI suggestions wait here until a person checks them. Nothing the AI produces becomes verified data without
        either high confidence (0.85 or more) or a reviewer's approval.
      </p>
      <div className="filters">
        <label>Show
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="pending">Waiting for review</option>
            <option value="approved">Approved by a reviewer</option>
            <option value="auto_approved">Approved automatically</option>
            <option value="rejected">Rejected</option>
          </select>
        </label>
      </div>
      {msg && <p role="status" className="notice">{msg}</p>}
      {res.loading && <Loading />}
      {res.error && <ErrorNote error={res.error} retry={res.reload} />}
      {res.data && (res.data.length === 0 ? <Empty>Nothing here.</Empty> : (
        <>
          <p className="muted">Showing {num(res.data.length)}, least confident first.</p>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Item</th><th>AI suggestion</th><th className="num">Confidence</th><th>Reason</th>{status === "pending" && <th>Decision</th>}</tr></thead>
              <tbody>{res.data.map((r) => (
                <ReviewRow key={r.staging_id} r={r} pending={status === "pending"} cats={cats.data || []} act={act} />
              ))}</tbody>
            </table>
          </div>
        </>
      ))}
    </>
  );
}

function ReviewRow({ r, pending, cats, act }) {
  const isCategory = r.target_entity === "complaint" && r.field_name === "category";
  const [value, setValue] = useState(r.extracted_value);
  return (
    <tr>
      <td>
        {isCategory ? (
          <>{r.complaint_text}<span className="cell-sub">{r.complaint_no}{r.project_id && <> on <Link to={`/projects/${r.project_id}`}>{r.project_name}</Link></>}</span></>
        ) : <>{r.target_entity}.{r.field_name}<span className="cell-sub">{r.filename}</span></>}
      </td>
      <td>
        {pending && isCategory ? (
          <select value={value} onChange={(e) => setValue(e.target.value)} aria-label="Category">
            {cats.map((c) => <option key={c.category_id}>{c.name}</option>)}
          </select>
        ) : r.extracted_value}
      </td>
      <td className="num">{Number(r.confidence).toFixed(2)}</td>
      <td className="muted" style={{ fontSize: ".875rem" }}>{r.source_snippet}{r.validation_note && <span className="cell-sub">{r.validation_note}</span>}</td>
      {pending && (
        <td style={{ whiteSpace: "nowrap" }}>
          <button className="btn-quiet" onClick={() => act(r, "approve", value !== r.extracted_value ? value : undefined)}>
            {value !== r.extracted_value ? "Save correction" : "Approve"}
          </button>{" "}
          <button className="btn-quiet btn-danger" onClick={() => act(r, "reject")}>Reject</button>
        </td>
      )}
    </tr>
  );
}
