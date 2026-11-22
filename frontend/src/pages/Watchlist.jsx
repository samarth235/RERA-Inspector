import { Link } from "react-router-dom";
import { api, date, pct, useApi, USER_ID } from "../api.js";
import { Band, Empty, ErrorNote, Loading, Status } from "../components.jsx";

export default function Watchlist({ notes }) {
  const res = useApi(`/users/${USER_ID}/watchlist`);
  const unread = (notes.data || []).filter((n) => !n.is_read).length;
  const markRead = async () => { await api(`/users/${USER_ID}/notifications/read`, { method: "POST" }); notes.reload(); };
  const remove = async (pid) => { await api(`/users/${USER_ID}/watchlist/${pid}`, { method: "DELETE" }); res.reload(); };
  return (
    <>
      <h1>Watchlist</h1>
      <p className="lede">Projects you are following. When a project's score moves by 5 points or changes risk band, a note appears here.</p>
      {res.loading && <Loading />}
      {res.error && <ErrorNote error={res.error} retry={res.reload} />}
      {res.data && (res.data.length === 0 ? (
        <Empty>You are not watching any project yet. Open a project and choose "Watch this project".</Empty>
      ) : (
        <div className="table-wrap">
          <table>
            <thead><tr><th>Project</th><th>Status</th><th className="num">Score</th><th>ML estimate</th><th>Watching since</th><th /></tr></thead>
            <tbody>{res.data.map((p) => (
              <tr key={p.project_id}>
                <td><Link to={`/projects/${p.project_id}`}>{p.name}</Link><span className="cell-sub">{p.promoter_name}</span></td>
                <td><Status status={p.status} /></td>
                <td className="num">{p.total_score != null ? <>{Math.round(p.total_score)} <Band band={p.risk_band} /></> : "—"}</td>
                <td><Band band={p.ml_band} kind="ml" /> <span className="muted">{pct(p.ml_probability)}</span></td>
                <td>{date(p.added_on)}</td>
                <td><button className="btn-quiet" onClick={() => remove(p.project_id)}>Stop watching</button></td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      ))}

      <h2>Notes{unread > 0 && ` (${unread} new)`}</h2>
      {unread > 0 && <button className="btn-quiet" onClick={markRead}>Mark all as read</button>}
      {(notes.data || []).length === 0 ? <p className="muted">No notes yet.</p> : (
        <ul>{notes.data.map((n) => (
          <li key={n.notification_id} style={{ fontWeight: n.is_read ? 400 : 600 }}>
            <Link to={`/projects/${n.project_id}`}>{n.message}</Link> <span className="muted">{date(n.created_on)}</span>
          </li>
        ))}</ul>
      )}
    </>
  );
}
