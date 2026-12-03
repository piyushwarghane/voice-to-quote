"use client";

import { cn } from "@/lib/utils";
import { STATUS } from "@/lib/api";
import { Skeleton } from "@/components/ui/skeleton";

const TONE: Record<string, string> = {
  neutral: "bg-muted text-muted-foreground",
  info: "bg-[var(--info-bg)] text-[var(--info)]",
  good: "bg-[var(--good-bg)] text-[var(--good)]",
  warn: "bg-[var(--warn-bg)] text-[var(--warn)]",
  bad: "bg-destructive/10 text-destructive",
};

export function StatusBadge({ status, className }: { status: string; className?: string }) {
  const s = STATUS[status] ?? { label: status, tone: "neutral" as const };
  return (
    <span className={cn("inline-flex h-5 items-center rounded-full px-2 text-[11px] font-bold whitespace-nowrap", TONE[s.tone], className)}>
      {s.label}
    </span>
  );
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
      <div className="min-w-0">
        <h1 className="text-3xl font-extrabold tracking-tight text-balance sm:text-4xl">{title}</h1>
        {subtitle && <p className="mt-1.5 text-sm text-muted-foreground">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="rounded-lg bg-card px-6 py-12 text-center">
      <p className="text-lg font-bold">{title}</p>
      {children && <div className="mt-1 text-sm text-muted-foreground">{children}</div>}
    </div>
  );
}

export function LoadingRows({ rows = 4 }: { rows?: number }) {
  return (
    <div className="space-y-2">
      {Array.from({ length: rows }, (_, i) => (
        <Skeleton key={i} className="h-14 w-full" />
      ))}
    </div>
  );
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <div role="alert" className="rounded-lg bg-destructive/10 px-4 py-3 text-sm font-medium text-destructive">
      {error instanceof Error ? error.message : "Something went wrong."}
    </div>
  );
}

/** Native select styled like the inputs: reliable on phones, no popup to manage. */
export function NativeSelect({ className, ...props }: React.ComponentProps<"select">) {
  return (
    <select
      className={cn(
        "h-10 cursor-pointer rounded-full border border-transparent bg-secondary px-4 text-sm outline-none hover:border-input focus-visible:border-foreground aria-invalid:border-destructive",
        className,
      )}
      {...props}
    />
  );
}

/** Small uppercase heading above a section, with an optional "see all" link on the right. */
export function SectionTitle({ children, action }: { children: React.ReactNode; action?: React.ReactNode }) {
  return (
    <div className="mb-3 flex items-end justify-between gap-3">
      <h2 className="text-xl font-bold tracking-tight">{children}</h2>
      {action && <div className="text-xs font-bold tracking-wider text-muted-foreground uppercase hover:text-foreground">{action}</div>}
    </div>
  );
}
