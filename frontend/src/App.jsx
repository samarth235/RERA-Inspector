import { NavLink, Route, Routes, useLocation } from "react-router-dom";
import { useEffect } from "react";
import { useApi, USER_ID } from "./api.js";
import { PageBoundary } from "./components.jsx";
import Home from "./pages/Home.jsx";
import Projects from "./pages/Projects.jsx";
import Project from "./pages/Project.jsx";
import Builders from "./pages/Builders.jsx";
import Builder from "./pages/Builder.jsx";
import Compare from "./pages/Compare.jsx";
import Watchlist from "./pages/Watchlist.jsx";
import Review from "./pages/Review.jsx";
import Sql from "./pages/Sql.jsx";
import Method from "./pages/Method.jsx";

const NAV = [
  ["/projects", "Projects"], ["/builders", "Builders"], ["/compare", "Compare"],
  ["/watchlist", "Watchlist"], ["/review", "Review queue"], ["/sql", "SQL Explorer"], ["/method", "How scoring works"],
];

export default function App() {
  const { pathname } = useLocation();
  // block body: some browsers return a Promise from scrollTo, which React would call as a cleanup
  useEffect(() => { window.scrollTo(0, 0); }, [pathname]);
  const notes = useApi(`/users/${USER_ID}/notifications`);
  const unread = (notes.data || []).filter((n) => !n.is_read).length;
  const stats = useApi("/stats");

  return (
    <>
      <a className="skip" href="#main">Skip to content</a>
      <header className="topbar">
        <NavLink to="/" className="brand" aria-label="RERA Inspector home">
          <span className="brand-mark" aria-hidden="true">RI</span>
          <span>RERA Inspector <small>Karnataka</small></span>
        </NavLink>
        <nav className="nav" aria-label="Main">
          {NAV.map(([to, label]) => (
            <NavLink key={to} to={to}>
              {label}
              {to === "/watchlist" && unread > 0 && <span className="count" aria-label={`${unread} unread`}>{unread}</span>}
              {to === "/review" && stats.data?.totals.pending_reviews > 0 && (
                <span className="count" aria-label="pending reviews">{stats.data.totals.pending_reviews}</span>
              )}
            </NavLink>
          ))}
        </nav>
      </header>
      <main id="main">
        <PageBoundary resetKey={pathname}>
        <Routes>
          <Route path="/" element={<Home stats={stats} />} />
          <Route path="/projects" element={<Projects />} />
          <Route path="/projects/:id" element={<Project />} />
          <Route path="/builders" element={<Builders />} />
          <Route path="/builders/:id" element={<Builder />} />
          <Route path="/compare" element={<Compare />} />
          <Route path="/watchlist" element={<Watchlist notes={notes} />} />
          <Route path="/review" element={<Review onChange={stats.reload} />} />
          <Route path="/sql" element={<Sql />} />
          <Route path="/method" element={<Method />} />
          <Route path="*" element={<p className="empty">This page does not exist. Use the menu above.</p>} />
        </Routes>
        </PageBoundary>
      </main>
      <footer className="footer">
        <p>
          Data from the Karnataka RERA portal (rera.karnataka.gov.in), checked into a database and scored by fixed rules.
          This highlights issues to look into. It is not a guarantee that a project is safe and not legal or investment advice.
        </p>
        <p className="muted">
          AI engine: {stats.data ? (stats.data.ai_mode === "gemini" ? `Gemini on Vertex AI (${stats.data.ai_model})` : "offline rule-based") : "…"}
        </p>
      </footer>
    </>
  );
}
