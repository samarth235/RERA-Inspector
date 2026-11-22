import { useCallback, useEffect, useState } from "react";

export const USER_ID = 1; // demo buyer (no login in this project)

export async function api(path, { method = "GET", body } = {}) {
  const res = await fetch(`/api${path}`, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ? String(data.detail) : `Request failed (${res.status})`);
  return data;
}

/** GET with loading/error state; re-fetches when `path` changes. path=null skips. */
export function useApi(path) {
  const [state, setState] = useState({ data: null, error: null, loading: !!path });
  const load = useCallback(() => {
    if (!path) return;
    setState((s) => ({ ...s, loading: true, error: null }));
    api(path)
      .then((data) => setState({ data, error: null, loading: false }))
      .catch((error) => setState({ data: null, error, loading: false }));
  }, [path]);
  useEffect(() => { load(); }, [load]);
  return { ...state, reload: load };
}

export const qs = (o) =>
  new URLSearchParams(Object.entries(o).filter(([, v]) => v !== "" && v != null && v !== false)).toString();

// ---------- formatting ----------
export function inr(n) {
  if (n == null || n === "") return "—";
  const v = Number(n);
  if (Math.abs(v) >= 1e7) return `₹${(v / 1e7).toLocaleString("en-IN", { maximumFractionDigits: 2 })} Cr`;
  if (Math.abs(v) >= 1e5) return `₹${(v / 1e5).toLocaleString("en-IN", { maximumFractionDigits: 2 })} L`;
  return `₹${v.toLocaleString("en-IN")}`;
}

export function date(d) {
  if (!d) return "—";
  return new Date(d).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
}

export const pct = (p, digits = 0) => (p == null ? "—" : `${(Number(p) * 100).toFixed(digits)}%`);
export const num = (n, digits = 0) => (n == null ? "—" : Number(n).toLocaleString("en-IN", { maximumFractionDigits: digits }));

export const FLAG_LABELS = {
  PENDING_APPROVAL: "Approvals not in force",
  EXPIRED_APPROVAL: "Approval expired",
  NO_QPR_ON_PORTAL: "No progress report on the portal",
  CONSTRUCTION_DELAY: "Construction behind schedule",
  PAST_PROMISED_COMPLETION: "Promised completion date has passed",
  REGISTRATION_EXPIRED: "RERA registration expired",
  REGISTRATION_EXPIRING: "RERA registration expiring soon",
  REGISTRATION_WITHDRAWN: "Registration withdrawn by the authority",
  REGISTRATION_REVOKED: "Registration revoked by the authority",
  MULTIPLE_EXTENSIONS: "Extended more than once",
  LATE_QPR_FILINGS: "Progress reports filed late",
  LOW_SALES: "Few units booked",
  UNRESOLVED_COMPLAINTS: "Unresolved complaints",
  ESCROW_NON_COMPLIANT: "No compliant project account",
  ACTIVE_LITIGATION: "Litigation disclosed",
  HIGH_DEBT: "High borrowing",
  EXCESS_WITHDRAWAL: "Withdrew more than was spent",
  WITHDRAWN_EXCEEDS_COLLECTED: "Withdrew more than buyers paid in",
  QPR_ANOMALY: "Unusual figures in progress report",
  ML_HIGH_DISTRESS_RISK: "Similar past projects mostly ran into trouble",
};
export const flagLabel = (t) => FLAG_LABELS[t] || t.replaceAll("_", " ").toLowerCase();
