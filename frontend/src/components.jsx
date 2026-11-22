import { Component, useEffect, useRef } from "react";

/** A crash inside one page shows a message instead of blanking the whole app. */
export class PageBoundary extends Component {
  state = { error: null };
  static getDerivedStateFromError(error) { return { error }; }
  componentDidUpdate(prev) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) this.setState({ error: null });
  }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="error" role="alert">
        <p>This page hit an error: {this.state.error.message}</p>
        <button className="btn-quiet" onClick={() => this.setState({ error: null })}>Try again</button>
      </div>
    );
  }
}
import Chart from "chart.js/auto";
import { Link } from "react-router-dom";

/** Rubber-stamp seal for the rule-based health score: the one bold element of the UI. */
export function Stamp({ score, band, size = 168 }) {
  const scored = score != null;
  const tone = scored ? band.toLowerCase() : "none";
  const label = scored ? `Health score ${Math.round(score)} of 100, ${band} risk` : "Not scored";
  const rim = scored ? "HEALTH SCORE  ✦  RULE-CHECKED  ✦  K-RERA DATA  ✦  " : "FULL PORTAL DETAILS NOT LOADED  ✦  ";
  return (
    <svg className={`stamp stamp-${tone}`} width={size} height={size} viewBox="0 0 200 200" role="img" aria-label={label}>
      <defs>
        <path id={`rim-${tone}`} d="M100,100 m-78,0 a78,78 0 1,1 156,0 a78,78 0 1,1 -156,0" />
      </defs>
      <circle cx="100" cy="100" r="96" className="stamp-line" strokeWidth="4" />
      <circle cx="100" cy="100" r="64" className="stamp-line" strokeWidth="2" />
      <text className="stamp-rim" aria-hidden="true">
        <textPath href={`#rim-${tone}`} textLength="486">{rim}</textPath>
      </text>
      <text x="100" y="110" textAnchor="middle" className="stamp-score" aria-hidden="true">
        {scored ? Math.round(score) : "—"}
      </text>
      <text x="100" y="138" textAnchor="middle" className="stamp-band" aria-hidden="true">
        {scored ? `${band} risk` : "not scored"}
      </text>
    </svg>
  );
}

export function Band({ band, kind = "rule" }) {
  if (!band) return <span className="muted">—</span>;
  return <span className={`band band-${band.toLowerCase()}`} title={kind === "ml" ? "ML estimate band" : "Rule score band"}>{band}</span>;
}

export function Status({ status }) {
  const tone = { Withdrawn: "high", Revoked: "high", Lapsed: "moderate", Completed: "low" }[status] || "neutral";
  return <span className={`status status-${tone}`}>{status}</span>;
}

export function Loading({ what = "Loading" }) {
  return <p className="loading" role="status">{what}…</p>;
}

export function ErrorNote({ error, retry }) {
  return (
    <div className="error" role="alert">
      <p>{error.message}</p>
      {retry && <button className="btn-quiet" onClick={retry}>Try again</button>}
    </div>
  );
}

export function Empty({ children }) {
  return <p className="empty">{children}</p>;
}

export function ProjectLink({ id, name }) {
  return <Link to={`/projects/${id}`}>{name}</Link>;
}

export function Pager({ total, limit, offset, onChange }) {
  if (total <= limit) return null;
  const page = Math.floor(offset / limit) + 1;
  const pages = Math.ceil(total / limit);
  return (
    <nav className="pager" aria-label="Pages">
      <button className="btn-quiet" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>
        Previous
      </button>
      <span>Page {page} of {pages.toLocaleString("en-IN")}</span>
      <button className="btn-quiet" disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>
        Next
      </button>
    </nav>
  );
}

const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();

/** Thin Chart.js wrapper: (re)creates the chart when config changes. */
export function ChartBox({ type, data, options, height = 240, label }) {
  const ref = useRef(null);
  useEffect(() => {
    Chart.defaults.font.family = "'Public Sans', system-ui, sans-serif";
    Chart.defaults.color = css("--muted");
    Chart.defaults.borderColor = css("--rule");
    const chart = new Chart(ref.current, {
      type, data,
      options: { responsive: true, maintainAspectRatio: false, animation: false,
                 plugins: { legend: { display: data.datasets.length > 1, position: "bottom" } }, ...options },
    });
    return () => chart.destroy();
  }, [type, data, options]);
  return (
    <div className="chart" style={{ height }}>
      <canvas ref={ref} role="img" aria-label={label} />
    </div>
  );
}

export const COLORS = {
  ink: () => css("--ink"), blue: () => css("--blue"), high: () => css("--high"),
  moderate: () => css("--moderate"), low: () => css("--low"), muted: () => css("--muted"),
};
