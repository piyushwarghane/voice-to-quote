"use client";

import { useEffect, useState } from "react";
import useSWRInfinite from "swr/infinite";
import { Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Empty, ErrorNote, LoadingRows, NativeSelect, PageHeader } from "@/components/bits";
import { QuoteList } from "@/components/quote-list";
import { cn } from "@/lib/utils";
import { fetcher, type QuoteRow } from "@/lib/api";

const KINDS = [
  { value: "", label: "All" },
  { value: "quote", label: "Quotes" },
  { value: "invoice", label: "Invoices" },
  { value: "estimate", label: "Estimates" },
];

const STATUSES = [
  { value: "", label: "Any status" },
  { value: "open", label: "With the customer" },
  { value: "awaiting_confirm", label: "Draft" },
  { value: "confirmed", label: "Ready to send" },
  { value: "accepted", label: "Accepted" },
  { value: "paid", label: "Paid" },
  { value: "rejected", label: "Rejected" },
  { value: "expired", label: "Expired" },
  { value: "cancelled", label: "Cancelled" },
];

const PAGE = 50;
type Page = { items: QuoteRow[]; has_more: boolean };

export default function QuotesPage() {
  const [kind, setKind] = useState("");
  const [status, setStatus] = useState("");
  const [text, setText] = useState("");
  const [q, setQ] = useState("");

  useEffect(() => {
    const t = setTimeout(() => setQ(text.trim()), 300);
    return () => clearTimeout(t);
  }, [text]);

  const key = (i: number, prev: Page | null) => {
    if (prev && !prev.has_more) return null;
    const p = new URLSearchParams({ limit: String(PAGE), offset: String(i * PAGE) });
    if (kind) p.set("kind", kind);
    if (status) p.set("status", status);
    if (q) p.set("q", q);
    return `/api/quotes?${p}`;
  };
  const { data, error, size, setSize, isLoading } = useSWRInfinite<Page>(key, fetcher);
  const items = data?.flatMap((p) => p.items) ?? [];
  const more = data?.[data.length - 1]?.has_more;

  return (
    <>
      <PageHeader title="Quotes & invoices" subtitle="Everything made from your voice notes and paper bills." />
      <div className="mb-5 flex flex-col gap-3 lg:flex-row lg:items-center">
        <div className="flex gap-2">
          {KINDS.map((k) => (
            <button
              key={k.value}
              onClick={() => setKind(k.value)}
              className={cn(
                "h-8 rounded-full bg-secondary px-4 text-sm font-medium transition-colors hover:bg-surface-hover",
                kind === k.value && "bg-foreground font-bold text-background hover:bg-foreground",
              )}
            >
              {k.label}
            </button>
          ))}
        </div>
        <NativeSelect value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status" className="lg:w-52">
          {STATUSES.map((s) => (
            <option key={s.value} value={s.value}>{s.label}</option>
          ))}
        </NativeSelect>
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute top-1/2 left-4 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input value={text} onChange={(e) => setText(e.target.value)} placeholder="Customer, number, phone or site" className="pl-10" />
        </div>
      </div>

      <ErrorNote error={error} />
      {isLoading ? <LoadingRows rows={6} /> : items.length === 0 ? (
        <Empty title={q || status || kind ? "Nothing matches" : "No quotes yet"}>
          {q || status || kind ? "Try a different search or filter." : "Send a voice note on WhatsApp to make your first quote."}
        </Empty>
      ) : (
        <>
          <QuoteList items={items} />
          {more && (
            <div className="mt-6 flex justify-center">
              <Button variant="outline" onClick={() => setSize(size + 1)}>Load more</Button>
            </div>
          )}
        </>
      )}
    </>
  );
}
