"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import useSWR from "swr";
import { Search } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Empty, ErrorNote, LoadingRows, PageHeader } from "@/components/bits";
import { date, fetcher, inr, phone, type Customer } from "@/lib/api";

export default function CustomersPage() {
  const { data, error } = useSWR<{ items: Customer[] }>("/api/customers", fetcher);
  const [q, setQ] = useState("");
  const items = useMemo(() => {
    const s = q.trim().toLowerCase();
    const all = data?.items ?? [];
    if (!s) return all;
    const digits = s.replace(/\D/g, "");
    return all.filter((c) => (c.name ?? "").toLowerCase().includes(s) || (digits.length >= 3 && (c.phone ?? "").includes(digits)));
  }, [data, q]);

  return (
    <>
      <PageHeader title="Customers" subtitle="Everyone you have sent a quote or invoice to." />
      <div className="relative mb-5 max-w-sm">
        <Search className="pointer-events-none absolute top-1/2 left-4 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name or phone" className="pl-10" />
      </div>
      <ErrorNote error={error} />
      {!data ? <LoadingRows rows={5} /> : items.length === 0 ? (
        <Empty title={q ? "Nobody matches" : "No customers yet"}>
          {q ? "Try another name or number." : "Customers appear here once you confirm a quote for them."}
        </Empty>
      ) : (
        <ul className="grid gap-2 sm:grid-cols-2 sm:gap-3 xl:grid-cols-3">
          {items.map((c) => (
            <li key={c.key}>
              <Link href={`/quotes/${c.last_quote_id}`} className="group block h-full rounded-lg bg-card p-4 transition-colors hover:bg-surface-hover">
                <div className="flex items-center gap-3">
                  <span className="flex size-12 shrink-0 items-center justify-center rounded-full bg-surface-hover text-base font-extrabold shadow-lift">
                    {(c.name || "?").trim().charAt(0).toUpperCase()}
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-bold">{c.name || "No name"}</p>
                    <p className="truncate text-sm text-muted-foreground">{phone(c.phone) || "No number"}</p>
                  </div>
                  {Number(c.due) > 0 && (
                    <span className="shrink-0 rounded-full bg-[var(--warn-bg)] px-2 py-0.5 text-[11px] font-bold text-[var(--warn)]">
                      owes {inr(c.due)}
                    </span>
                  )}
                </div>
                <dl className="mt-4 grid grid-cols-3 gap-2 text-sm">
                  <div><dt className="text-[11px] font-bold tracking-wider text-muted-foreground uppercase">Quotes</dt><dd className="font-bold tabular-nums">{c.quotes}{c.accepted > 0 && <span className="text-xs text-[var(--good)]"> · {c.accepted} ✓</span>}</dd></div>
                  <div><dt className="text-[11px] font-bold tracking-wider text-muted-foreground uppercase">Quoted</dt><dd className="font-bold tabular-nums">{inr(c.quoted)}</dd></div>
                  <div><dt className="text-[11px] font-bold tracking-wider text-muted-foreground uppercase">Last</dt><dd className="font-bold">{date(c.last_activity)}</dd></div>
                </dl>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
