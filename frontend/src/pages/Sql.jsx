import { useState } from "react";
import { useApi } from "../api.js";
import { ErrorNote, Loading } from "../components.jsx";

export default function Sql() {
  const list = useApi("/sql");
  const [key, setKey] = useState(null);
  const current = (list.data || []).find((q) => q.key === key) || list.data?.[0];
  const run = useApi(current ? `/sql/${current.key}` : null);
  return (
    <>
      <h1>SQL Explorer</h1>
      <p className="lede">Fixed, read-only queries on the live data, each showing a database feature the project uses.</p>
      {list.loading && <Loading />}
      {list.error && <ErrorNote error={list.error} />}
      {list.data && (
        <div style={{ display: "grid", gridTemplateColumns: "minmax(14rem, 18rem) 1fr", gap: "2rem" }} className="sql-layout">
          <nav aria-label="Queries">
            <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
              {list.data.map((q) => (
                <li key={q.key} style={{ marginBottom: ".5rem" }}>
                  <button className="btn-quiet" style={{ textAlign: "left", width: "100%", fontWeight: q.key === current.key ? 700 : 400 }}
                          aria-current={q.key === current.key} onClick={() => setKey(q.key)}>
                    {q.title}<span className="cell-sub">{q.feature}</span>
                  </button>
                </li>
              ))}
            </ul>
          </nav>
          <div style={{ minWidth: 0 }}>
            <h2 style={{ marginTop: 0 }}>{current.title}</h2>
            <p className="muted">{current.feature}</p>
            <pre className="sql">{current.sql}</pre>
            {run.loading && <Loading what="Running" />}
            {run.error && <ErrorNote error={run.error} />}
            {run.data && (
              <>
                <p className="muted">{run.data.rows.length} rows{run.data.rows.length === 500 ? " (first 500)" : ""}</p>
                <div className="table-wrap">
                  <table>
                    <thead><tr>{run.data.columns.map((c) => <th key={c}>{c}</th>)}</tr></thead>
                    <tbody>{run.data.rows.map((r, i) => (
                      <tr key={i}>{run.data.columns.map((c) => <td key={c}>{r[c] == null ? "—" : String(r[c])}</td>)}</tr>
                    ))}</tbody>
                  </table>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </>
  );
}
