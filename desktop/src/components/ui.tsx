import React, { ReactNode } from "react";

export const Card = ({ children, className = "" }: { children: ReactNode; className?: string }) => (
  <div className={`bg-white dark:bg-slate-900 rounded-2xl shadow-card border border-slate-200/70 dark:border-slate-800 p-5 ${className}`}>{children}</div>
);

export const Btn = ({ children, onClick, variant = "primary", disabled }: { children: ReactNode; onClick?: () => void; variant?: "primary" | "ghost" | "danger" | "soft"; disabled?: boolean }) => {
  const styles = {
    primary: "bg-brand-600 hover:bg-brand-700 text-white shadow-sm",
    ghost: "bg-transparent hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-700 dark:text-slate-200 border border-slate-200 dark:border-slate-700",
    danger: "bg-red-50 hover:bg-red-100 text-red-600 border border-red-200",
    soft: "bg-brand-50 text-brand-700 hover:bg-brand-100",
  } as const;
  return <button disabled={disabled} onClick={onClick} className={`${styles[variant]} disabled:opacity-40 rounded-xl px-3.5 py-2 text-sm font-medium transition inline-flex items-center gap-1.5`}>{children}</button>;
};

export const Field = ({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) => (
  <label className="block">
    <span className="block text-xs font-semibold uppercase tracking-wide text-slate-400 mb-1.5">{label}</span>
    {children}
    {hint && <span className="block text-xs text-slate-400 mt-1">{hint}</span>}
  </label>
);

export const Input = (props: React.InputHTMLAttributes<HTMLInputElement>) => (
  <input {...props} className="w-full rounded-xl border border-slate-200 dark:border-slate-700 dark:bg-slate-800 px-3 py-2.5 text-sm focus:ring-2 focus:ring-brand-500/40 focus:border-brand-500 transition" />
);
export const Select = (props: React.SelectHTMLAttributes<HTMLSelectElement>) => (
  <select {...props} className="w-full rounded-xl border border-slate-200 dark:border-slate-700 dark:bg-slate-800 px-3 py-2.5 text-sm focus:ring-2 focus:ring-brand-500/40" />
);

const STATE_STYLES: Record<string, string> = {
  LIVE: "bg-emerald-50 text-emerald-700 border-emerald-200", FALLBACK: "bg-amber-50 text-amber-700 border-amber-200",
  CONNECTING: "bg-sky-50 text-sky-700 border-sky-200", STARTING: "bg-sky-50 text-sky-700 border-sky-200",
  RECONNECTING: "bg-amber-50 text-amber-700 border-amber-200", STOPPED: "bg-slate-100 text-slate-500 border-slate-200",
  FAILED: "bg-red-50 text-red-600 border-red-200", CREATED: "bg-slate-100 text-slate-500 border-slate-200",
  QUEUED: "bg-amber-50 text-amber-700 border-amber-200", VALIDATING: "bg-sky-50 text-sky-700 border-sky-200",
};
export const StateBadge = ({ state }: { state: string }) => (
  <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-bold tracking-wide ${STATE_STYLES[state] || STATE_STYLES.CREATED}`}>
    {state === "LIVE" && <span className="live-dot w-1.5 h-1.5 rounded-full bg-emerald-500" />}
    {state}
  </span>
);

export const Stat = ({ label, value, sub, accent }: { label: string; value: string; sub?: string; accent?: string }) => (
  <Card><div className="text-xs font-semibold uppercase tracking-wide text-slate-400">{label}</div>
    <div className={`text-2xl font-bold mt-1 ${accent || ""}`}>{value}</div>
    {sub && <div className="text-xs text-slate-400 mt-0.5">{sub}</div>}</Card>
);

export const Bar = ({ pct, color = "bg-brand-500" }: { pct: number; color?: string }) => (
  <div className="h-2 rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden"><div className={`h-full rounded-full transition-all ${color}`} style={{ width: `${Math.min(100, Math.max(0, pct))}%` }} /></div>
);

export const Empty = ({ title, sub }: { title: string; sub: string }) => (
  <div className="text-center py-14 fade-up"><div className="text-slate-800 dark:text-slate-100 font-semibold">{title}</div><div className="text-sm text-slate-400 mt-1">{sub}</div></div>
);
