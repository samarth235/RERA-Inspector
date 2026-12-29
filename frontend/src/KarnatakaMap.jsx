import { useState } from "react";
import { Link } from "react-router-dom";
import { num } from "./api.js";
import map from "./karnataka.json";

// the boundary file predates the 2021 split, so Vijayanagara is drawn (and added up) inside Ballari
const MERGED = { Ballari: ["Ballari", "Vijayanagara"] };

const METRICS = {
  projects: { label: "Projects", value: (d) => d.projects, text: num },
  lapsed: { label: "Past deadline", value: (d) => Math.round((100 * d.lapsed) / d.projects), text: (v) => `${v}%` },
};

const listUrl = (district) => `/projects?tab=all&district=${encodeURIComponent(district)}`;

function combine(rows) {
  const sum = (k) => rows.reduce((s, r) => s + Number(r[k]), 0);
  const scored = sum("scored");
  return {
    projects: sum("projects"), ongoing: sum("ongoing"), lapsed: sum("lapsed"), scored,
    high_risk: sum("high_risk"), open_complaints: sum("open_complaints"),
    avg_score: scored ? (rows.reduce((s, r) => s + Number(r.avg_score || 0) * r.scored, 0) / scored).toFixed(1) : "—",
  };
}

export default function KarnatakaMap({ rows }) {
  const [metricKey, setMetric] = useState("projects");
  const [active, setActive] = useState("Bengaluru Urban");
  const metric = METRICS[metricKey];

  const byName = Object.fromEntries(rows.map((r) => [r.district, r]));
  const shapes = map.districts.map((s) => {
    const names = MERGED[s.name] || [s.name];
    const data = combine(names.map((n) => byName[n]).filter(Boolean));
    return { ...s, names, data, v: data.projects ? metric.value(data) : 0 };
  });

  // five classes with about the same number of districts each, so Bengaluru doesn't wash out the rest
  const sorted = shapes.map((s) => s.v).sort((a, b) => a - b);
  const breaks = [1, 2, 3, 4].map((i) => sorted[Math.floor((i * sorted.length) / 5)]);
  const shade = (v) => breaks.filter((b) => v >= b).length;
  const edges = [sorted[0], ...breaks, sorted[sorted.length - 1]];
  const current = shapes.find((s) => s.name === active) || shapes[0];
  const d = current.data;

  return (
    <figure className={`kmap kmap-${metricKey}`}>
      <div className="kmap-toggle" role="group" aria-label="Shade districts by">
        {Object.entries(METRICS).map(([k, m]) => (
          <button key={k} type="button" aria-pressed={k === metricKey} onClick={() => setMetric(k)}>{m.label}</button>
        ))}
      </div>

      <div className="kmap-stage">
        <svg viewBox={`-8 -8 ${map.width + 16} ${map.height + 16}`} preserveAspectRatio="xMaxYMid meet"
             aria-label="Map of Karnataka districts">
          {shapes.map((s) => (
            <Link key={s.name} to={listUrl(s.name)}
                  aria-label={`${s.names.join(" and ")}: ${metric.label} ${metric.text(s.v)}`}
                  onMouseEnter={() => setActive(s.name)} onFocus={() => setActive(s.name)}
                  onClick={(e) => { // touch has no hover: first tap shows the details, second opens the list
                    if (e.nativeEvent.pointerType === "touch" && active !== s.name) { e.preventDefault(); setActive(s.name); }
                  }}>
              <path d={s.d} className={`q${shade(s.v)}`} style={{ animationDelay: `${(map.height - s.y) * 0.5}ms` }} />
            </Link>
          ))}
          <path d={current.d} className="kmap-outline" />
          {shapes.map((s) => (
            <text key={s.name} x={s.x} y={s.y} className={shade(s.v) > 2 ? "on-dark" : undefined}>{metric.text(s.v)}</text>
          ))}
        </svg>

        <div className="kmap-card">
          <h2>{current.names.join(" and ")}</h2>
          <dl>
            <div><dt>Registered projects</dt><dd>{num(d.projects)}</dd></div>
            <div><dt>Ongoing</dt><dd>{num(d.ongoing)}</dd></div>
            <div><dt>Past deadline</dt><dd>{num(d.lapsed)}</dd></div>
            <div><dt>Average health score</dt><dd>{d.avg_score}</dd></div>
            <div><dt>High-risk projects</dt><dd>{num(d.high_risk)}</dd></div>
            <div><dt>Open complaints</dt><dd>{num(d.open_complaints)}</dd></div>
          </dl>
          <p>{current.names.map((n) => <Link key={n} to={listUrl(n)}>View {current.names.length > 1 ? `${n} ` : ""}projects</Link>)}</p>
        </div>
      </div>

      <figcaption>
        <ul className="kmap-legend" aria-label={`${metric.label} per district`}>
          {[0, 1, 2, 3, 4].map((i) => (
            <li key={i}><i className={`q${i}`} />{metric.text(edges[i])} to {metric.text(i === 4 ? edges[5] : edges[i + 1] - 1)}</li>
          ))}
        </ul>
        {metricKey === "lapsed" && "Share of projects whose registration ran out with no completion filed. "}
        Select a district to list its projects. Vijayanagara is shown within Ballari.
      </figcaption>
    </figure>
  );
}
