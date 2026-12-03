import { cn } from "@/lib/utils";

/** Mannchaha mark: a voice waveform in a green disc. */
export function LogoMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" aria-hidden className={cn("size-8 shrink-0", className)}>
      <circle cx="16" cy="16" r="16" fill="var(--primary)" />
      <g fill="#000">
        <rect x="6.6" y="12.0" width="3.8" height="8" rx="1.9" />
        <rect x="11.6" y="8.0" width="3.8" height="16" rx="1.9" />
        <rect x="16.6" y="10.5" width="3.8" height="11" rx="1.9" />
        <rect x="21.6" y="13.5" width="3.8" height="5" rx="1.9" />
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
