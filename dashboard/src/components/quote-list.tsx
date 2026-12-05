"use client";

import Link from "next/link";
import { ChevronRight, FileText, Receipt } from "lucide-react";
import { StatusBadge } from "@/components/bits";
import { cn } from "@/lib/utils";
import { date, inr, phone, type QuoteRow } from "@/lib/api";

/** Cover tile for a quote or invoice row: quotes get the green wash, invoices a blue one. */
export function DocCover({ kind, className }: { kind: string; className?: string }) {
  const invoice = kind === "invoice";
  const Icon = invoice ? Receipt : FileText;
  return (
    <span
      className={cn(
        "flex size-11 shrink-0 items-center justify-center rounded-md shadow-lift",
        invoice ? "bg-linear-135 from-[#539df5] to-[#2a5ea8] text-white" : "bg-linear-135 from-[#1ed760] to-[#127a38] text-black",
        className,
      )}
    >
      <Icon className="size-5" strokeWidth={2.25} />
    </span>
  );
}

/** Track-list style rows: cover, name and details, amount. Works the same on phones and desktops. */
export function QuoteList({ items }: { items: QuoteRow[] }) {
  return (
    <ul className="-mx-2 flex flex-col">
      {items.map((q) => (
        <li key={q.id}>
          <Link
            href={`/quotes/${q.id}`}
            className="group flex items-center gap-3 rounded-md px-2 py-2 transition-colors hover:bg-surface-hover focus-visible:bg-surface-hover focus-visible:outline-none"
          >
            <DocCover kind={q.kind} />
            <div className="min-w-0 flex-1">
              <div className="flex min-w-0 items-center gap-2">
                <p className="truncate font-bold">{q.customer_name || phone(q.customer_phone) || "No customer name"}</p>
                <StatusBadge status={q.status} className="hidden sm:inline-flex" />
              </div>
              <p className="mt-0.5 truncate text-[13px] text-muted-foreground">
                {q.kind === "invoice" ? "Invoice" : q.kind === "estimate" ? "Estimate" : "Quote"} {q.number ?? "(draft)"} · {date(q.sent_at ?? q.created_at)}
                {q.open_questions > 0 && ` · ${q.open_questions} question${q.open_questions > 1 ? "s" : ""} open`}
              </p>
            </div>
            <div className="flex shrink-0 flex-col items-end gap-1">
              <p className="font-bold tabular-nums">{inr(q.total)}</p>
              <StatusBadge status={q.status} className="sm:hidden" />
            </div>
            <ChevronRight className="hidden size-4 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 sm:block" />
          </Link>
        </li>
      ))}
    </ul>
  );
}
