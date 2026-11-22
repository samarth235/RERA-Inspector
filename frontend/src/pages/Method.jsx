import { useState } from "react";
import { Link } from "react-router-dom";
import { api, pct, useApi } from "../api.js";
import { Band, ErrorNote, Loading } from "../components.jsx";

const PARTS = [
  ["Approvals", "Share of the project's applicable NOCs that are granted (70 when none are published)."],
  ["Delay", "Construction progress against time elapsed, minus 10 per registration extension, 5 per late progress report, and 25 once the promised date has passed."],
  ["Sales", "Units booked against an expected level for the stage of construction."],
  ["Complaints", "Unresolved complaints weighted by category severity, per 100 units."],
  ["Builder record", "The builder's other projects' scores, years on K-RERA, and any disclosed litigation."],
];

export default function Method() {
  const models = useApi("/score-models");
  const ml = useApi("/ml/models");
  const dis = useApi("/ml/disagreements?limit=15");
  const [busy, setBusy] = useState(false);
  const activate = async (id) => {
    setBusy(true);
    try { await api(`/score-models/${id}/activate`, { method: "POST" }); models.reload(); } finally { setBusy(false); }
  };
  const distress = (ml.data || []).find((m) => m.task === "distress" && m.is_active);
  const anomaly = (ml.data || []).find((m) => m.task === "qpr_anomaly" && m.is_active);
  const match = (ml.data || []).find((m) => m.task === "entity_match" && m.is_active);

  return (
    <>
      <h1>How scoring works</h1>
      <p className="lede">
        Three independent signals, so no single one decides. The health score comes from fixed SQL rules; the machine
        learning adds evidence; the AI only explains.
      </p>

      <h2>Health score: rules in the database</h2>
      <p>
        A stored function in PostgreSQL scores each project with full portal details from 0 to 100. Every rule that fires
        writes a red flag with the exact figures, so each score can be traced back to its records.
        Low risk is 75 and above, Moderate 50 to 74, High below 50. A registration withdrawn or revoked by the authority caps the score at 40.
      </p>
      <div className="table-wrap" style={{ maxWidth: "52rem" }}>
        <table><tbody>{PARTS.map(([k, v]) => <tr key={k}><th scope="row">{k}</th><td>{v}</td></tr>)}</tbody></table>
      </div>
      <h3>Weights</h3>
      {models.loading && <Loading />}
      {models.error && <ErrorNote error={models.error} />}
      {models.data && (
        <div className="table-wrap" style={{ maxWidth: "52rem" }}>
          <table>
            <thead><tr><th>Version</th><th>Weights</th><th /></tr></thead>
            <tbody>{models.data.map((m) => (
              <tr key={m.model_id}>
                <td>{m.version}<span className="cell-sub">{m.description}</span></td>
                <td>{Object.entries(m.weights).map(([k, w]) => `${k} ${pct(w)}`).join(", ")}</td>
                <td>{m.is_active ? <b>In use</b> : <button className="btn-quiet" disabled={busy} onClick={() => activate(m.model_id)}>Use and rescore all</button>}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}

      <h2>Machine learning: evidence, not verdicts</h2>
      {ml.loading && <Loading />}
      {distress && (
        <>
          <h3>Distress estimate</h3>
          <p>
            A gradient-boosting model trained on {distress.metrics.n_labelled.toLocaleString("en-IN")} Karnataka projects
            whose outcome is already known: withdrawn or revoked, more than 12 months past the promised date, or complained
            about. It sees only what was known on the day a project was registered (builder history, promised duration,
            district, type), so it cannot peek at the outcome.
          </p>
          <div className="table-wrap" style={{ maxWidth: "40rem" }}>
            <table>
              <thead><tr><th>Test</th><th className="num">AUC</th><th className="num">Simple baseline</th></tr></thead>
              <tbody>
                <tr><td>5-fold cross-validation</td><td className="num">{distress.metrics.cv5.auc}</td><td className="num">{distress.metrics.cv5.baseline_auc}</td></tr>
                <tr><td>Trained on 2017–2020, tested on 2021 onward</td><td className="num">{distress.metrics.temporal.auc}</td><td className="num">{distress.metrics.temporal.baseline_auc}</td></tr>
              </tbody>
            </table>
          </div>
          <p className="muted">
            AUC 0.5 is a coin toss and 1.0 is perfect. Calibration: {distress.metrics.cv5.calibration
              .map((c) => `predicted ${pct(c.predicted)} → observed ${pct(c.observed)}`).join(", ")}.
          </p>
        </>
      )}
      {anomaly && (
        <>
          <h3>Unusual progress reports</h3>
          <p>
            An Isolation Forest learns what normal quarterly figures look like across {anomaly.metrics.n_projects} projects
            and flags the {anomaly.metrics.n_anomalies} most unusual, such as withdrawing far more than buyers paid in, or
            progress going backwards. These are early warnings, before a project is late.
          </p>
        </>
      )}
      {match && (
        <>
          <h3>Linking complaints to projects</h3>
          <p>
            Complaint records name the respondent in free text. Fuzzy name matching linked {(match.metrics.scoped + match.metrics.global_project).toLocaleString("en-IN")} complaints
            to projects and {match.metrics.promoter_only} to builders. It is tuned to prefer no link over a wrong one:
            phase numbers must agree, and builder names are compared on their distinctive words.
          </p>
        </>
      )}
      {dis.data?.length > 0 && (
        <>
          <h3>Where the rules and the model disagree</h3>
          <p className="muted">Worth a closer look: one signal says Low, the other says High.</p>
          <div className="table-wrap" style={{ maxWidth: "52rem" }}>
            <table>
              <thead><tr><th>Project</th><th>Rules</th><th>ML estimate</th></tr></thead>
              <tbody>{dis.data.map((r) => (
                <tr key={r.project_id}>
                  <td><Link to={`/projects/${r.project_id}`}>{r.name}</Link></td>
                  <td>{Math.round(r.total_score)} <Band band={r.rule_band} /></td>
                  <td><Band band={r.ml_band} /> {pct(r.probability)}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        </>
      )}

      <h2>AI: explanations only</h2>
      <p>
        Gemini writes plain-language explanations and answers questions using only the records on a project's page.
        Any risk it mentions that does not match a real red flag is removed, and it says so when the records do not
        contain an answer. It also sorts complaints into categories; uncertain ones go to the <Link to="/review">review queue</Link>.
      </p>
    </>
  );
}
