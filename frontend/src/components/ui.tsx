import type { ButtonHTMLAttributes, ReactNode } from "react";

/** Phase 1 shared design-system components (master brief §8).
 *  Pages adopt these incrementally in Phases 2-4; no API logic lives here. */

const PATHS: Record<string, string> = {
  home: "M3 11l9-8 9 8v10a1 1 0 0 1-1 1h-5v-7h-6v7H4a1 1 0 0 1-1-1z",
  box: "M12 2l9 5v10l-9 5-9-5V7z M3 7l9 5 9-5 M12 12v10",
  list: "M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01",
  user: "M12 12a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM4 22c1.5-4 5-6 8-6s6.5 2 8 6",
  bike: "M5 17a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19 17a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM5 14l4-7h4l3 7M9 7h6",
  grid: "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
  pin: "M12 21s-7-6-7-11a7 7 0 0 1 14 0c0 5-7 11-7 11zM12 13a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
  shield: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z",
};
export function Icon({ name, size = 20 }: { name: string; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={PATHS[name] ?? PATHS.box} />
    </svg>
  );
}

type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "accent" | "ghost" | "danger" };
export function Button({ variant = "primary", className = "", ...rest }: BtnProps) {
  const v = variant === "accent" ? " amber" : variant === "ghost" ? " ghost" : variant === "danger" ? " danger" : "";
  return <button className={`btn${v} ${className}`.trim()} {...rest} />;
}

export function StatusBadge({ status }: { status: string }) {
  const s = status.toLowerCase();
  const tone = /deliver|complete|paid|approved|online/.test(s) ? "ok"
    : /cancel|fail|reject|expired|suspend/.test(s) ? "bad"
    : /search|pending|await|progress|assigned|picked/.test(s) ? "warn" : "neutral";
  return <span className={`yk-badge yk-badge-${tone}`}>{status.replaceAll("_", " ")}</span>;
}

export function Skeleton({ lines = 3 }: { lines?: number }) {
  return <div className="yk-skeleton" role="status" aria-label="Loading">
    {Array.from({ length: lines }, (_, i) => <div key={i} className="yk-skeleton-line" />)}
  </div>;
}

export function EmptyState({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return <div className="yk-empty"><h3>{title}</h3>{children && <p>{children}</p>}{action}</div>;
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return <div className="warn" role="alert"><strong>Something went wrong.</strong> {message}
    {onRetry && <div style={{ marginTop: ".6rem" }}><Button variant="ghost" onClick={onRetry}>Try again</Button></div>}
  </div>;
}

export function KpiCard({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return <article className="card yk-kpi"><span className="yk-kpi-label">{label}</span>
    <strong className="yk-kpi-value">{value}</strong>{hint && <span className="hint">{hint}</span>}</article>;
}

export function PriceSummary({ rows, total }: { rows: [string, string][]; total: [string, string] }) {
  return <table className="yk-price"><tbody>
    {rows.map(([k, v]) => <tr key={k}><td>{k}</td><td>{v}</td></tr>)}
    <tr className="total"><td>{total[0]}</td><td>{total[1]}</td></tr>
  </tbody></table>;
}

export function Timeline({ stages, current }: { stages: string[]; current: number }) {
  return <ol className="timeline">{stages.map((s, i) =>
    <li key={s} className={i <= current ? "done" : ""} aria-current={i === current ? "step" : undefined}>{s}</li>)}</ol>;
}
