"use client";

import Link from "next/link";
import { ChevronRight } from "lucide-react";
import { StatusBadge } from "@/components/bits";
import { date, inr, phone, type QuoteRow } from "@/lib/api";

/** Card list on phones, table-like rows on wider screens. */
export function QuoteList({ items }: { items: QuoteRow[] }) {
  return (
    <ul className="divide-y overflow-hidden rounded-xl border bg-card">
      {items.map((q) => (
        <li key={q.id}>
          <Link href={`/quotes/${q.id}`} className="flex items-center gap-3 px-4 py-3 transition-colors hover:bg-muted/50">
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <p className="truncate font-medium">{q.customer_name || phone(q.customer_phone) || "No customer name"}</p>
                <StatusBadge status={q.status} />
              </div>
              <p className="mt-0.5 truncate text-xs text-muted-foreground">
                {q.kind === "invoice" ? "Invoice" : "Quote"} {q.number ?? "(draft)"} · {date(q.sent_at ?? q.created_at)}
                {q.open_questions > 0 && ` · ${q.open_questions} question${q.open_questions > 1 ? "s" : ""} open`}
              </p>
            </div>
            <p className="shrink-0 font-medium tabular-nums">{inr(q.total)}</p>
            <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
          </Link>
        </li>
      ))}
    </ul>
  );
}
