import { useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, date, flagLabel, inr, num, pct, useApi, USER_ID } from "../api.js";
import { Band, ChartBox, COLORS, Empty, ErrorNote, Loading, Stamp, Status } from "../components.jsx";

const SEVERITY_ORDER = ["Critical", "High", "Medium", "Low"];
const COMPONENT_LABELS = { approval: "Approvals", delay: "Delay", sales: "Sales", complaint: "Complaints", builder: "Builder record" };
const LINE_OPTIONS = { scales: { y: { min: 0, max: 100, ticks: { callback: (v) => `${v}%` } } } };
const MONEY_OPTIONS = { scales: { y: { ticks: { callback: (v) => inr(v) } } } };

export default function Project() {
  const { id } = useParams();
  const res = useApi(`/projects/${id}`);
  const watch = useApi(`/users/${USER_ID}/watchlist`);
  if (res.loading) return <Loading what="Opening project" />;
  if (res.error) return <ErrorNote error={res.error} retry={res.reload} />;
  const d = res.data;
  const watching = (watch.data || []).some((w) => String(w.project_id) === id);
  return <Dossier d={d} id={id} watching={watching} reloadWatch={watch.reload} reload={res.reload} />;
}

function Dossier({ d, id, watching, reloadWatch, reload }) {
  const o = d.overview;
  const toggleWatch = async () => {
    await api(`/users/${USER_ID}/watchlist/${id}`, { method: watching ? "DELETE" : "POST" });
    reloadWatch();
  };
  return (
    <article>
      <div className="project-head">
        <div>
          <p className="muted" style={{ margin: 0 }}><Link to="/projects">Projects</Link> / {o.district}</p>
          <h1>{o.name}</h1>
          <ul className="meta">
            <li><Status status={o.status} /></li>
            <li>{o.rera_reg_no}</li>
            <li>by <Link to={`/builders/${o.promoter_id}`}>{o.promoter_name}</Link></li>
            <li>{o.taluk}, {o.district}</li>
            <li>{o.project_type}{o.total_units ? `, ${num(o.total_units)} units` : ""}</li>
          </ul>
        </div>
        <div className="actions">
          <button className="btn-quiet" onClick={toggleWatch} aria-pressed={watching}>
            {watching ? "Stop watching" : "Watch this project"}
          </button>
          <Link className="btn-quiet" to={`/compare?ids=${id}`}>Compare</Link>
        </div>
      </div>

      <Verdict d={d} />
      <Evidence d={d} />
      <AiPanel d={d} id={id} reload={reload} />
      <Timeline d={d} />
      <Progress d={d} />
      <Complaints d={d} id={id} reload={reload} />
      <Records d={d} id={id} />
    </article>
  );
}

function Verdict({ d }) {
  const { score, ml, overview: o } = d;
  return (
    <section className="verdict" aria-label="Risk verdict">
      <div className="stamp-in"><Stamp score={score?.total_score} band={score?.risk_band} /></div>
      <div className="verdict-text">
        {score ? (
          <p>
            The rules give this project <strong>{Math.round(score.total_score)} out of 100</strong> ({score.risk_band} risk),
            based on {d.flags.length ? `${d.flags.length} red flag${d.flags.length > 1 ? "s" : ""}` : "no red flags"} in its
            portal records. {d.rank && <>It ranks {d.rank.rank_in_district} of {d.rank.scored_in_district} scored projects in {o.district}.</>}
          </p>
        ) : (
          <p className="notice">
            Only the registration entry of this project is loaded, not its full portal details, so it has no
            rule-based score yet. The estimate below and the registration history are still real data.
          </p>
        )}
        {ml && <MlLine ml={ml} />}
      </div>
    </section>
  );
}

function factorValue(f) {
  const v = Number(f.feature_value);
  if (f.feature === "promised construction time") return `${Math.round(v)} months`;
  if (f.feature === "builder's past distress rate") return f.feature_value === "none" ? "no history" : pct(v);
  if (f.feature === "registered after its own deadline") return v ? "yes" : "no";
  return f.feature_value;
}

function MlLine({ ml }) {
  const max = Math.max(0.05, ...ml.factors.map((f) => Math.abs(Number(f.delta))));
  return (
    <div className="ml-line">
      <p style={{ marginBottom: ".25rem" }}>
        Among similar past projects, <strong>{pct(ml.probability)}</strong> ran into trouble (withdrawn, over a year
        late, or complained about). ML estimate: <Band band={ml.ml_band} kind="ml" />
      </p>
      <p className="muted" style={{ fontSize: ".875rem" }}>
        A statistical estimate from registration-time facts, not a finding about this project.
        {ml.outcome_known && <> This project's real outcome is already known: {ml.actual_label ? "it did run into trouble" : "it did not"}.</>}
      </p>
      {ml.factors.length > 0 && (
        <ul className="factors" aria-label="What moved the estimate">
          {ml.factors.map((f) => {
            const v = Number(f.delta);
            const w = `${(Math.abs(v) / max) * 50}%`;
            return (
              <li key={f.feature}>
                <span>{f.feature}: <b>{factorValue(f)}</b></span>
                <span className="factor-bar" aria-hidden="true"><i className={v > 0 ? "up" : "down"} style={{ width: w }} /></span>
                <span className={v > 0 ? "sev-high" : "sev-low"} style={{ textAlign: "right" }}>{v > 0 ? "+" : ""}{Math.round(v * 100)} pts</span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

function Evidence({ d }) {
  if (!d.score) return null;
  const flags = [...d.flags].sort((a, b) => SEVERITY_ORDER.indexOf(a.severity) - SEVERITY_ORDER.indexOf(b.severity));
  const comp = ["approval", "delay", "sales", "complaint", "builder"];
  const weight = Object.fromEntries(d.weights.map((w) => [w.component, Number(w.weight)]));
  return (
    <section>
      <h2>Why: the evidence</h2>
      {flags.length ? (
        <ul className="evidence">
          {flags.map((f) => (
            <li key={f.flag_type}>
              <span className={`sev sev-${f.severity.toLowerCase()}`}>{f.severity}</span>
              <div><strong>{flagLabel(f.flag_type)}</strong><span>{f.detail}</span></div>
            </li>
          ))}
        </ul>
      ) : <Empty>No rule raised a flag for this project.</Empty>}
      <h3>How the score adds up</h3>
      <div className="table-wrap" style={{ maxWidth: "40rem" }}>
        <table>
          <thead><tr><th>Part</th><th className="num">Score</th><th className="num">Weight</th><th className="num">Adds</th></tr></thead>
          <tbody>
            {comp.map((c) => (
              <tr key={c}>
                <td>{COMPONENT_LABELS[c]}</td>
                <td className="num">{Math.round(d.score[`${c}_score`])}</td>
                <td className="num">{pct(weight[c])}</td>
                <td className="num">{(d.score[`${c}_score`] * (weight[c] || 0)).toFixed(1)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function AiPanel({ d, id }) {
  const saved = d.summary ? { ...JSON.parse(d.summary.summary_text), model: d.summary.model_name, created_on: d.summary.created_on } : null;
  const [summary, setSummary] = useState(saved);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [q, setQ] = useState("");
  const [qa, setQa] = useState([]);

  const explain = async () => {
    setBusy(true); setErr(null);
    try { setSummary(await api(`/projects/${id}/summary`, { method: "POST" })); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  };
  const ask = async (e) => {
    e.preventDefault();
    const question = q.trim();
    if (question.length < 3) return;
    setBusy(true); setErr(null);
    try { const a = await api(`/projects/${id}/ask`, { method: "POST", body: { question } }); setQa((x) => [a, ...x]); setQ(""); }
    catch (e2) { setErr(e2); } finally { setBusy(false); }
  };

  return (
    <section>
      <h2>In plain words</h2>
      {summary ? (
        <div className="ai-box">
          <p>{summary.summary}</p>
          {summary.questions_to_ask?.length > 0 && (<><h3>Ask the builder or K-RERA</h3>
            <ul>{summary.questions_to_ask.map((x) => <li key={x}>{x}</li>)}</ul></>)}
          <p className="src">Written by {summary.model} from the records on this page. It explains the score; it does not set it.</p>
        </div>
      ) : <p className="muted">Get a short explanation of this project's risks, written only from the records on this page.</p>}
      <div className="actions">
        <button className="btn" onClick={explain} disabled={busy}>{busy ? "Working…" : summary ? "Explain again" : "Explain this project"}</button>
      </div>
      <form className="ask" onSubmit={ask}>
        <label htmlFor="ask-q" className="skip">Ask a question about this project</label>
        <input id="ask-q" type="text" value={q} onChange={(e) => setQ(e.target.value)} maxLength={500}
               placeholder="Ask about this project, e.g. how much has the builder withdrawn?" />
        <button className="btn-quiet" disabled={busy || q.trim().length < 3}>Ask</button>
      </form>
      {err && <ErrorNote error={err} />}
      {qa.length > 0 && (
        <dl className="qa">
          {qa.map((a) => (
            <div key={a.run_id}>
              <dt>{a.question}</dt>
              <dd>{a.answer}{!a.can_answer && <span className="muted"> (not in the records)</span>}</dd>
              {a.facts_used?.length > 0 && <dd className="muted" style={{ fontSize: ".8125rem" }}>Based on: {a.facts_used.join("; ")}</dd>}
            </div>
          ))}
        </dl>
      )}
    </section>
  );
}

function Timeline({ d }) {
  const o = d.overview;
  const today = new Date().toISOString().slice(0, 10);
  const events = [
    o.approved_on && { at: o.approved_on, text: "Registered with K-RERA" },
    o.start_date && { at: o.start_date, text: "Construction start declared" },
    { at: o.promised_completion, text: "Completion promised to buyers", late: !o.completion_applied_on && o.promised_completion < today },
    ...d.extensions.map((e) => ({ at: e.granted_on, text: `${e.reason} extension: deadline moved from ${date(e.old_valid_upto)} to ${date(e.new_valid_upto)}`, derived: e.data_origin === "derived" })),
    o.completion_applied_on && { at: o.completion_applied_on, text: "Builder applied for completion" },
    ...d.qpr.filter((q) => q.filed_on).map((q) => ({ at: q.filed_on, text: `Progress report for quarter ending ${date(q.quarter_end)}: ${num(q.overall_pct_done)}% done`, late: q.is_late })),
    { at: today, text: "Today" },
  ].filter(Boolean).sort((a, b) => (a.at < b.at ? -1 : 1));
  return (
    <section>
      <h2>Timeline</h2>
      {o.status_reason && <p className="notice">Authority's remark: {o.status_reason}</p>}
      <ol className="timeline">
        {events.map((e, i) => (
          <li key={i}>
            <time dateTime={e.at}>{date(e.at)}</time>
            <span className={e.late ? "late" : undefined}>
              {e.text}{e.late && " (late)"}{e.derived && <span className="origin" title="Date not published; taken as the old deadline">derived date</span>}
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}

function Progress({ d }) {
  const qpr = d.qpr;
  const pctData = useMemo(() => ({
    labels: qpr.map((q) => date(q.quarter_end)),
    datasets: [{ label: "Construction complete", data: qpr.map((q) => q.overall_pct_done), borderColor: COLORS.blue(), backgroundColor: COLORS.blue(), tension: 0.2 }],
  }), [qpr]);
  const moneyRows = qpr.filter((q) => q.amount_withdrawn != null);
  const moneyData = useMemo(() => ({
    labels: moneyRows.map((q) => date(q.quarter_end)),
    datasets: [
      { label: "Collected from buyers", data: moneyRows.map((q) => q.amount_collected), backgroundColor: COLORS.low() },
      { label: "Withdrawn from project account", data: moneyRows.map((q) => q.amount_withdrawn), backgroundColor: COLORS.high() },
      { label: "Construction cost incurred", data: moneyRows.map((q) => q.cost_incurred), backgroundColor: COLORS.muted() },
    ],
  }), [moneyRows.length, qpr]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!qpr.length && !d.inventory.length) {
    return (
      <section>
        <h2>Progress and money</h2>
        <Empty>No quarterly progress report is published on the portal for this project.</Empty>
      </section>
    );
  }
  const booked = d.inventory.reduce((s, i) => s + i.booked_units, 0);
  const total = d.inventory.reduce((s, i) => s + i.sanctioned_units, 0);
  return (
    <section>
      <h2>Progress and money</h2>
      <p className="muted">From the quarterly progress reports the builder files with K-RERA.</p>
      <div className="grid-2">
        {qpr.length > 0 && <ChartBox type="line" data={pctData} options={LINE_OPTIONS} label="Construction progress by quarter" />}
        {moneyRows.length > 0 && <ChartBox type="bar" data={moneyData} options={MONEY_OPTIONS} label="Money collected, withdrawn and spent by quarter" />}
      </div>
      {total > 0 && (
        <>
          <h3>Units booked: {num(booked)} of {num(total)} ({pct(booked / total)})</h3>
          <div className="table-wrap" style={{ maxWidth: "36rem" }}>
            <table>
              <thead><tr><th>Type</th><th className="num">Units</th><th className="num">Booked</th><th className="num">Carpet area</th></tr></thead>
              <tbody>{d.inventory.map((i) => (
                <tr key={i.unit_type}><td>{i.unit_type}</td><td className="num">{num(i.sanctioned_units)}</td>
                  <td className="num">{num(i.booked_units)}</td><td className="num">{i.carpet_area_sqm ? `${num(i.carpet_area_sqm)} m²` : "—"}</td></tr>
              ))}</tbody>
            </table>
          </div>
        </>
      )}
      {d.work.length > 0 && (
        <details style={{ marginTop: "1.25rem" }}>
          <summary>Work items in the latest report ({d.work.length})</summary>
          <div className="table-wrap" style={{ marginTop: ".75rem" }}>
            <table>
              <thead><tr><th>Work</th><th>Group</th><th className="num">Done</th><th>Planned finish</th><th>Actual finish</th></tr></thead>
              <tbody>{d.work.map((w) => (
                <tr key={w.name}><td>{w.name}</td><td>{w.category}</td><td className="num">{num(w.pct_done)}%</td>
                  <td>{date(w.expected_completion)}</td><td>{date(w.actual_completion)}</td></tr>
              ))}</tbody>
            </table>
          </div>
        </details>
      )}
    </section>
  );
}

function Complaints({ d, id, reload }) {
  const [text, setText] = useState("");
  const [relief, setRelief] = useState("");
  const [state, setState] = useState(null);
  const file = async (e) => {
    e.preventDefault();
    setState({ busy: true });
    try {
      const r = await api("/complaints", { method: "POST", body: { project_id: Number(id), description: text.trim(), relief_sought: relief.trim() || null } });
      setState({ done: r }); setText(""); setRelief(""); reload();
    } catch (err) { setState({ error: err }); }
  };
  return (
    <section>
      <h2>Complaints ({d.complaints.length})</h2>
      {d.complaints.length ? (
        <div className="table-wrap">
          <table>
            <thead><tr><th>Filed</th><th>Complaint</th><th>Category</th><th>Status</th></tr></thead>
            <tbody>{d.complaints.map((c) => (
              <tr key={c.complaint_id}>
                <td>{date(c.filed_on)}<span className="cell-sub">{c.complaint_no}</span></td>
                <td>{c.relief_sought || c.description}
                  {c.match_confidence != null && c.match_confidence < 1 && <span className="origin" title="Linked to this project by name matching">matched {pct(c.match_confidence)}</span>}
                  {c.data_origin === "user" && <span className="origin">filed here</span>}
                  {c.outcome && <span className="cell-sub">Outcome: {c.outcome}</span>}</td>
                <td>{c.category || <span className="muted">awaiting review</span>}</td>
                <td>{c.status}<span className="cell-sub">{c.portal_status}</span></td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      ) : <Empty>No complaint against this project is on record.</Empty>}
      <details style={{ marginTop: "1.25rem" }}>
        <summary>Report a problem with this project</summary>
        <form onSubmit={file} style={{ maxWidth: "40rem", marginTop: ".75rem" }}>
          <p className="muted">Saved here and classified by the AI. To get a legal remedy, also file it on the K-RERA portal.</p>
          <label htmlFor="c-text">What happened (at least 20 characters)</label>
          <textarea id="c-text" value={text} onChange={(e) => setText(e.target.value)} minLength={20} maxLength={5000} required />
          <label htmlFor="c-relief" style={{ display: "block", marginTop: ".75rem" }}>What you want (optional)</label>
          <input id="c-relief" type="text" value={relief} onChange={(e) => setRelief(e.target.value)} style={{ width: "100%" }} />
          <div className="actions"><button className="btn" disabled={state?.busy || text.trim().length < 20}>Report problem</button></div>
          {state?.done && <p role="status">Reported as {state.done.complaint_no}{state.done.classification?.category && `, classified as ${state.done.classification.category}`}.</p>}
          {state?.error && <ErrorNote error={state.error} />}
        </form>
      </details>
    </section>
  );
}

function Records({ d, id }) {
  const [raw, setRaw] = useState(null);
  const o = d.overview;
  const loadRaw = (e) => {
    if (e.target.open && !raw) api(`/projects/${id}/portal-record`).then(setRaw).catch((err) => setRaw({ error: err.message }));
  };
  return (
    <section>
      <h2>Records</h2>
      <div className="grid-2">
        <div>
          <h3>Builder</h3>
          <dl className="kv">
            <dt>Name</dt><dd><Link to={`/builders/${o.promoter_id}`}>{d.promoter.name}</Link></dd>
            <dt>Type</dt><dd>{d.promoter.entity_type || "—"}</dd>
            <dt>PAN</dt><dd>{d.promoter.pan || "—"}</dd>
            <dt>Company / firm no.</dt><dd>{d.promoter.cin_llpin || "—"}</dd>
            <dt>On K-RERA since</dt><dd>{d.promoter.exp_years_post_rera} years</dd>
          </dl>
          <h3>Project account (escrow)</h3>
          {d.escrow ? (
            <dl className="kv"><dt>Bank</dt><dd>{d.escrow.bank_name}</dd><dt>Branch</dt><dd>{d.escrow.branch || "—"}</dd><dt>IFSC</dt><dd>{d.escrow.ifsc || "—"}</dd></dl>
          ) : <p className="muted">Not on record.</p>}
        </div>
        <div>
          <h3>Registration</h3>
          <dl className="kv">
            <dt>Application</dt><dd>{o.application_no || "—"}</dd>
            <dt>Registered</dt><dd>{date(o.approved_on)}</dd>
            <dt>Promised completion</dt><dd>{date(o.promised_completion)}</dd>
            <dt>Valid until</dt><dd>{date(o.reg_valid_upto)}</dd>
            <dt>Project cost</dt><dd>{inr(o.est_cost)}</dd>
            <dt>Approving authority</dt><dd>{o.approving_authority || "—"}</dd>
            <dt>Address</dt><dd>{o.address || "—"}</dd>
          </dl>
          {d.approvals.length > 0 && (
            <>
              <h3>Approvals and NOCs</h3>
              <ul>{d.approvals.map((a) => <li key={a.name}>{a.name}: <b>{a.status}</b></li>)}</ul>
            </>
          )}
        </div>
      </div>
      <details onToggle={loadRaw} style={{ marginTop: "1.5rem" }}>
        <summary>Full portal record (from MongoDB)</summary>
        <p className="muted">Everything parsed from the portal page, including what the relational tables leave out.</p>
        {raw ? <pre className="sql" style={{ maxHeight: "28rem" }}>{JSON.stringify(raw, null, 2)}</pre> : <Loading />}
      </details>
    </section>
  );
}
