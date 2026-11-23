"use client";

import Link from "next/link";
import useSWR from "swr";
import { ArrowRight, CircleAlert } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Empty, ErrorNote, LoadingRows, PageHeader } from "@/components/bits";
import { QuoteList } from "@/components/quote-list";
import { fetcher, inr, type Me, type Payments, type QuoteRow, type Stats } from "@/lib/api";

function Tile({ label, value, hint, href }: { label: string; value: string; hint?: string; href?: string }) {
  const body = (
    <Card size="sm" className="h-full transition-colors hover:bg-muted/40">
      <CardContent>
        <p className="text-xs font-medium text-muted-foreground">{label}</p>
        <p className="mt-1 text-2xl font-semibold tabular-nums tracking-tight">{value}</p>
        {hint && <p className="mt-0.5 text-xs text-muted-foreground">{hint}</p>}
      </CardContent>
    </Card>
  );
  return href ? <Link href={href}>{body}</Link> : body;
}

function minutes(m: number | null) {
  if (m === null) return "—";
  if (m < 60) return `${Math.round(m)} min`;
  return `${(m / 60).toFixed(1)} h`;
}

export default function HomePage() {
  const { data: me } = useSWR<Me>("/api/me", fetcher);
  const { data: stats, error } = useSWR<Stats>("/api/stats", fetcher);
  const { data: pay } = useSWR<Payments>("/api/payments", fetcher);
  const { data: recent } = useSWR<{ items: QuoteRow[] }>("/api/quotes?limit=6", fetcher);

  const setup = me && [
    me.rate_items === 0 && { text: "Add your rates so voice notes get priced", href: "/rate-card" },
    !me.has_upi && { text: "Add your UPI ID so customers can pay you", href: "/settings" },
  ].filter(Boolean) as { text: string; href: string }[];

  return (
    <>
      <PageHeader title={me?.owner_name ? `Namaste, ${me.owner_name.split(" ")[0]}` : "Namaste"} subtitle="Send a voice note on WhatsApp to make a new quote." />

      {setup && setup.length > 0 && (
        <div className="mb-5 space-y-2">
          {setup.map((s) => (
            <Link key={s.href} href={s.href} className="flex items-center gap-3 rounded-xl border border-[var(--warn)]/30 bg-[var(--warn-bg)] px-4 py-3 text-sm text-[var(--warn)]">
              <CircleAlert className="size-4 shrink-0" />
              <span className="flex-1 font-medium">{s.text}</span>
              <ArrowRight className="size-4" />
            </Link>
          ))}
        </div>
      )}

      <ErrorNote error={error} />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Tile label="Customers owe you" value={stats ? inr(stats.amount_due) : "…"} hint={pay ? `${pay.dues.length} payment${pay.dues.length === 1 ? "" : "s"} due` : undefined} href="/payments" />
        <Tile label="Collected (30 days)" value={stats ? inr(stats.collected_30d) : "…"} />
        <Tile label="Quoted (30 days)" value={stats ? inr(stats.quoted_30d) : "…"} hint={stats ? `${stats.quotes_sent} quotes sent in all` : undefined} />
        <Tile
          label="Quotes accepted"
          value={stats ? (stats.accept_rate === null ? "—" : `${Math.round(stats.accept_rate * 100)}%`) : "…"}
          hint={stats ? `${stats.quotes_accepted} of ${stats.quotes_sent}` : undefined}
        />
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-[1fr_340px]">
        <section>
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-sm font-semibold">Recent quotes &amp; invoices</h2>
            <Link href="/quotes" className="text-sm text-primary hover:underline">All</Link>
          </div>
          {!recent ? <LoadingRows /> : recent.items.length === 0 ? (
            <Empty title="No quotes yet">Send a voice note with the items and sizes on WhatsApp. It will show up here.</Empty>
          ) : <QuoteList items={recent.items} />}
        </section>

        <aside className="space-y-6">
          <Card size="sm">
            <CardHeader><CardTitle>Payments due</CardTitle></CardHeader>
            <CardContent>
              {!pay ? <LoadingRows rows={2} /> : pay.dues.length === 0 ? (
                <p className="text-sm text-muted-foreground">Nothing due right now.</p>
              ) : (
                <ul className="space-y-2.5">
                  {pay.dues.slice(0, 5).map((d) => (
                    <li key={`${d.kind}-${d.ref_id}`} className="flex items-start justify-between gap-3 text-sm">
                      <div className="min-w-0">
                        <p className="truncate font-medium">{d.who}</p>
                        <p className="truncate text-xs text-muted-foreground">{d.label}</p>
                      </div>
                      <p className="shrink-0 font-medium tabular-nums">{inr(d.amount)}</p>
                    </li>
                  ))}
                  <li><Link href="/payments" className="text-sm text-primary hover:underline">Mark payments received →</Link></li>
                </ul>
              )}
            </CardContent>
          </Card>

          <Card size="sm">
            <CardHeader><CardTitle>How fast you quote</CardTitle></CardHeader>
            <CardContent>
              <dl className="space-y-2 text-sm">
                <div className="flex justify-between gap-3"><dt className="text-muted-foreground">Voice note → sent to customer</dt><dd className="font-medium tabular-nums">{stats ? minutes(stats.median_minutes_to_send) : "…"}</dd></div>
                <div className="flex justify-between gap-3"><dt className="text-muted-foreground">Corrections per quote</dt><dd className="font-medium tabular-nums">{stats?.avg_corrections ?? "—"}</dd></div>
                <div className="flex justify-between gap-3"><dt className="text-muted-foreground">Accepted → advance received</dt><dd className="font-medium tabular-nums">{stats?.median_days_to_advance != null ? `${stats.median_days_to_advance} days` : "—"}</dd></div>
                {stats && stats.drafts_open > 0 && (
                  <p className="pt-1 text-xs text-[var(--warn)]">{stats.drafts_open} draft{stats.drafts_open > 1 ? "s" : ""} waiting for your ✅ on WhatsApp.</p>
                )}
              </dl>
            </CardContent>
          </Card>
        </aside>
      </div>
    </>
  );
}
