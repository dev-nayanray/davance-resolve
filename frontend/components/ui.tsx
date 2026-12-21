/** Shared UI components — Task 08 premium dashboard. */

import { ReactNode } from "react";

// ─── Card ──────────────────────────────────────────────────────────────
export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return <div className={`card ${className}`}>{children}</div>;
}

// ─── Badge ─────────────────────────────────────────────────────────────
const BADGE_STYLES: Record<string, string> = {
  PENDING: "bg-slate-700 text-slate-200",
  QUEUED: "bg-blue-900 text-blue-200",
  RUNNING: "bg-blue-900 text-blue-300 animate-pulse",
  SUCCEEDED: "bg-green-900 text-green-300",
  APPROVED: "bg-green-900 text-green-400",
  WAITING_APPROVAL: "bg-amber-900 text-amber-300",
  CHANGES_REQUESTED: "bg-amber-900 text-amber-400",
  FAILED: "bg-red-900 text-red-300",
  BLOCKED: "bg-red-900 text-red-400",
  NEEDS_REVIEW: "bg-purple-900 text-purple-300",
  SUPERSEDED: "bg-zinc-700 text-zinc-400",
  CANCELLED: "bg-zinc-700 text-zinc-400",
  REJECTED: "bg-red-900 text-red-400",
  PASS: "bg-green-900 text-green-400",
  PASS_WITH_WARNINGS: "bg-amber-900 text-amber-300",
  FAIL: "bg-red-900 text-red-400",
  COMPLETED: "bg-green-900 text-green-400",
  CREATED: "bg-slate-700 text-slate-200",
  ANALYZING: "bg-blue-900 text-blue-200",
  PLANNING: "bg-blue-900 text-blue-200",
  EDITING: "bg-blue-900 text-blue-200",
  COLOR: "bg-blue-900 text-blue-200",
  FUSION: "bg-blue-900 text-blue-200",
  AUDIO: "bg-blue-900 text-blue-200",
  RIGHTS_REVIEW: "bg-amber-900 text-amber-300",
  QC: "bg-blue-900 text-blue-200",
  EXPORTING: "bg-blue-900 text-blue-200",
  READY_FOR_APPROVAL: "bg-amber-900 text-amber-300",
  PUBLISHED: "bg-green-900 text-green-400",
  manual: "bg-green-900 text-green-300",
  pending: "bg-slate-700 text-slate-200",
  published: "bg-green-900 text-green-400",
  approved: "bg-green-900 text-green-400",
  failed: "bg-red-900 text-red-400",
};

export function Badge({ status, children }: { status?: string; children: ReactNode }) {
  const style = BADGE_STYLES[status || ""] || "bg-slate-700 text-slate-200";
  return (
    <span className={`inline-block px-2 py-0.5 rounded-full text-xs font-semibold ${style}`}>
      {children || status}
    </span>
  );
}

/** Badge for task, project and work statuses ("COMPLETED — NOT VERIFIED" → status-COMPLETED-NOT-VERIFIED). */
export function StatusBadge({ status }: { status: string }) {
  return <span className={`status-badge status-${status.replace(/[^A-Za-z_]+/g, "-")}`}>{status.replaceAll("_", " ")}</span>;
}

// ─── Button ────────────────────────────────────────────────────────────
type ButtonProps = {
  children: ReactNode;
  onClick?: () => void;
  variant?: "primary" | "secondary" | "danger" | "success";
  disabled?: boolean;
  className?: string;
};

export function Button({ children, onClick, variant = "secondary", disabled, className = "" }: ButtonProps) {
  const variants: Record<string, string> = {
    primary: "bg-blue-600 hover:bg-blue-700 text-white",
    secondary: "bg-slate-700 hover:bg-slate-600 text-slate-200",
    danger: "bg-red-700 hover:bg-red-800 text-red-100",
    success: "bg-green-700 hover:bg-green-800 text-green-100",
  };
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className={`px-3 py-1.5 rounded-lg text-sm font-medium transition-colors disabled:opacity-50 disabled:cursor-not-allowed ${variants[variant]} ${className}`}
    >
      {children}
    </button>
  );
}

// ─── Spinner ─────────────────────────────────────────────────────────
export function Spinner({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="flex items-center justify-center py-12 text-slate-400">
      <svg className="animate-spin h-6 w-6 mr-3" viewBox="0 0 24 24">
        <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" fill="none" />
        <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
      </svg>
      {label}
    </div>
  );
}

// ─── EmptyState ───────────────────────────────────────────────────────
export function EmptyState({ icon, title, description, action }: { icon?: string; title: string; description?: string; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center py-16 text-center">
      <div className="text-4xl mb-3 opacity-50">{icon || "📋"}</div>
      <h3 className="text-lg font-medium text-slate-300 mb-1">{title}</h3>
      {description && <p className="text-sm text-slate-500 max-w-md">{description}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

// ─── ErrorState ───────────────────────────────────────────────────────
export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="flex flex-col items-center justify-center py-12 text-center">
      <div className="text-4xl mb-3">⚠️</div>
      <h3 className="text-lg font-medium text-red-400 mb-1">Something went wrong</h3>
      <p className="text-sm text-slate-500 mb-4">{message}</p>
      {onRetry && <Button onClick={onRetry} variant="secondary">Retry</Button>}
    </div>
  );
}

// ─── StatCard ─────────────────────────────────────────────────────────
export function StatCard({ label, value, icon, accent = "blue" }: { label: string; value: ReactNode; icon?: string; accent?: "blue" | "green" | "red" | "amber" | "purple" }) {
  const accents: Record<string, string> = {
    blue: "border-blue-800/50",
    green: "border-green-800/50",
    red: "border-red-800/50",
    amber: "border-amber-800/50",
    purple: "border-purple-800/50",
  };
  return (
    <div className={`bg-slate-800/60 border ${accents[accent]} rounded-xl p-4`}>
      <div className="flex items-center justify-between">
        <span className="text-sm text-slate-400">{label}</span>
        {icon && <span className="text-lg opacity-60">{icon}</span>}
      </div>
      <div className="text-2xl font-bold mt-2 text-slate-100">{value}</div>
    </div>
  );
}

// ─── ProgressBar ──────────────────────────────────────────────────────
export function ProgressBar({ value, max = 100 }: { value: number; max?: number }) {
  const pct = Math.min(100, (value / max) * 100);
  return (
    <div className="w-full bg-slate-700 rounded-full h-1.5 overflow-hidden">
      <div className="bg-blue-600 h-full rounded-full transition-all duration-500" style={{ width: `${pct}%` }} />
    </div>
  );
}

// ─── SectionHeader ────────────────────────────────────────────────────
export function SectionHeader({ title, subtitle, action }: { title: string; subtitle?: string; action?: ReactNode }) {
  return (
    <div className="flex items-center justify-between mb-4">
      <div>
        <h2 className="text-lg font-semibold text-slate-100">{title}</h2>
        {subtitle && <p className="text-sm text-slate-400 mt-0.5">{subtitle}</p>}
      </div>
      {action}
    </div>
  );
}
