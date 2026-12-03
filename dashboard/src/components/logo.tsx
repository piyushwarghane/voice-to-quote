import { cn } from "@/lib/utils";

/** Mannchaha mark: a voice waveform in a green disc. */
export function LogoMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" aria-hidden className={cn("size-8 shrink-0", className)}>
      <circle cx="16" cy="16" r="16" fill="var(--primary)" />
      <g fill="#000">
        <rect x="7.5" y="13" width="2.6" height="6" rx="1.3" />
        <rect x="12" y="9" width="2.6" height="14" rx="1.3" />
        <rect x="16.5" y="11.5" width="2.6" height="9" rx="1.3" />
        <rect x="21" y="14" width="2.6" height="4" rx="1.3" />
      </g>
    </svg>
  );
}

export function Logo({ className }: { className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-2", className)}>
      <LogoMark />
      <span className="text-lg font-extrabold tracking-tight">Mannchaha</span>
    </span>
  );
}
