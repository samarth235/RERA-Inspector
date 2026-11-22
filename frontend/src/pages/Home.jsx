import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { flagLabel, num, useApi } from "../api.js";
import { Band, ChartBox, COLORS, ErrorNote, Loading } from "../components.jsx";

const BAR_OPTIONS = { indexAxis: "y", scales: { x: { grid: { display: false } } } };

export default function Home({ stats }) {
  const [q, setQ] = useState("");
  const go = useNavigate();
  const trending = useApi("/activity/trending");
  const t = stats.data?.totals;

  const complaintChart = useMemo(() => stats.data && {
    labels: stats.data.complaint_categories.map((c) => c.category),
    datasets: [{ data: stats.data.complaint_categories.map((c) => c.n), backgroundColor: COLORS.blue(), borderRadius: 3 }],
  }, [stats.data]);

  return (
    <>
      <section className="hero">
        <h1>Check a Karnataka RERA project before you pay</h1>
        <p className="lede">
          Delays, extensions, complaints and the builder's track record, pulled from the K-RERA portal and checked
          against fixed rules. Every risk comes with the record it is based on.
        </p>
        <form className="search-big" role="search"
              onSubmit={(e) => { e.preventDefault(); go(`/projects?q=${encodeURIComponent(q.trim())}`); }}>
          <label htmlFor="home-q" className="skip">Project, builder, registration number or taluk</label>
          <input id="home-q" type="search" value={q} onChange={(e) => setQ(e.target.value)} autoFocus
                 placeholder="Project, builder, RERA number or taluk, e.g. Sobha, Anekal" />
          <button className="btn">Search projects</button>
        </form>
        {t && (
          <ul className="facts">
            <li><b>{num(t.projects)}</b><span>registered projects</span></li>
            <li><b>{num(t.scored_projects)}</b><span>scored from full portal details</span></li>
            <li><b>{num(t.promoters)}</b><span>builders</span></li>
            <li><b>{num(t.complaints)}</b><span>complaints on record</span></li>
          </ul>
        )}
      </section>

      {stats.loading && <Loading />}
      {stats.error && <ErrorNote error={stats.error} retry={stats.reload} />}
      {stats.data && (
        <div className="cols">
          <section>
            <h2>What goes wrong most often</h2>
            <p className="muted">Red flags across all scored projects.</p>
            <div className="table-wrap">
              <table>
                <tbody>
                  {stats.data.top_flags.map((f) => (
                    <tr key={f.flag_type}><td>{flagLabel(f.flag_type)}</td><td className="num">{num(f.n)}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <section>
            <h2>What buyers complain about</h2>
            <p className="muted">Complaints filed with K-RERA, grouped by the AI classifier.</p>
            <ChartBox type="bar" data={complaintChart} height={300} label="Complaints by category"
                      options={BAR_OPTIONS} />
          </section>
          <section>
            <h2>Being looked at this week</h2>
            {trending.data?.projects?.length ? (
              <div className="table-wrap">
                <table>
                  <tbody>
                    {trending.data.projects.map((p) => (
                      <tr key={p.project_id}>
                        <td><Link to={`/projects/${p.project_id}`}>{p.name}</Link></td>
                        <td><Band band={p.risk_band} /></td>
                        <td className="num">{p.views} views</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : <p className="muted">No project views logged yet. Open a project and it will show up here.</p>}
          </section>
          <section>
            <h2>Districts</h2>
            <div className="table-wrap">
              <table>
                <thead><tr><th>District</th><th className="num">Projects</th><th className="num">Scored</th><th className="num">Avg score</th></tr></thead>
                <tbody>
                  {stats.data.by_district.map((d) => (
                    <tr key={d.district}>
                      <td><Link to={`/projects?district=${encodeURIComponent(d.district)}`}>{d.district}</Link></td>
                      <td className="num">{num(d.projects)}</td><td className="num">{num(d.scored)}</td>
                      <td className="num">{d.avg_score ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
    </>
  );
}
