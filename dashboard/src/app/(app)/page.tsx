"use client";

import Link from "next/link";
import { useSyncExternalStore } from "react";
import useSWR from "swr";
import { ArrowRight, CircleAlert, FileText, IndianRupee, ListChecks, Mic, Users, type LucideIcon } from "lucide-react";
import { Empty, ErrorNote, LoadingRows, SectionTitle } from "@/components/bits";
import { QuoteList } from "@/components/quote-list";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";
import { fetcher, inr, type Me, type Payments, type QuoteRow, type Stats } from "@/lib/api";

function greeting() {
  // Contractors are in India: greet by IST, whatever the browser's zone.
  const h = Number(new Intl.DateTimeFormat("en-IN", { hour: "numeric", hourCycle: "h23", timeZone: "Asia/Kolkata" }).format(new Date()));
  return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
}

const noSubscribe = () => () => {};

/** Time-of-day greeting, read only in the browser (the clock is not available while prerendering). */
function Greeting() {
  const text = useSyncExternalStore(noSubscribe, greeting, () => null);
  // Empty until the browser reads the clock; min-h keeps the heading from jumping.
  return <p className="min-h-5 text-sm font-bold text-muted-foreground">{text}</p>;
}

/** Compact shortcut card: cover on the left, label, and a round green arrow that appears on hover. */
function Shortcut({ href, label, sub, icon: Icon, cover }: { href: string; label: string; sub?: string; icon: LucideIcon; cover: string }) {
  return (
    <Link
      href={href}
      className="group relative flex items-center gap-3 overflow-hidden rounded-md bg-foreground/[0.07] pr-3 transition-colors hover:bg-foreground/[0.14]"
    >
      <span className={cn("flex size-14 shrink-0 items-center justify-center shadow-lift sm:size-16", cover)}>
        <Icon className="size-6" strokeWidth={2.25} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm font-bold">{label}</span>
        {sub && <span className="block truncate text-xs text-muted-foreground">{sub}</span>}
      </span>
      <span className="hidden size-9 shrink-0 translate-y-1 items-center justify-center rounded-full bg-primary text-primary-foreground opacity-0 shadow-float transition-all group-hover:translate-y-0 group-hover:opacity-100 sm:flex">
        <ArrowRight className="size-4" strokeWidth={2.5} />
      </span>
    </Link>
  );
}

function Stat({ label, value, hint, href, accent }: { label: string; value?: string; hint?: string; href?: string; accent?: boolean }) {
  const body = (
    <div className={cn("h-full rounded-lg bg-card p-4 transition-colors sm:p-5", href && "hover:bg-surface-hover")}>
      <p className="text-xs font-bold tracking-wider text-muted-foreground uppercase">{label}</p>
      {value === undefined ? (
        <Skeleton className="mt-3 h-8 w-24" />
      ) : (
        <p className={cn("mt-2 text-2xl font-extrabold tracking-tight tabular-nums sm:text-3xl", accent && "text-brand-ink")}>{value}</p>
      )}
      {hint && <p className="mt-1 text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
  return href ? <Link href={href} className="block h-full">{body}</Link> : body;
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

  const firstName = me?.owner_name?.split(" ")[0];
  const dues = pay?.dues.length;

  return (
    <>
      {/* Hero */}
      <section className="mb-6 sm:mb-8">
        <Greeting />
        <h1 className="mt-1 text-4xl font-extrabold tracking-tight text-balance sm:text-5xl lg:text-6xl">
          Namaste{firstName ? `, ${firstName}` : ""}
        </h1>
        <p className="mt-3 flex items-center gap-2 text-sm text-muted-foreground">
          <span className="flex size-6 items-center justify-center rounded-full bg-primary text-primary-foreground">
            <Mic className="size-3.5" strokeWidth={2.5} />
          </span>
          Send a voice note on WhatsApp to make a new quote.
        </p>
      </section>

      {setup && setup.length > 0 && (
        <div className="mb-6 grid gap-2 sm:grid-cols-2">
          {setup.map((s) => (
            <Link
              key={s.href}
              href={s.href}
              className="flex items-center gap-3 rounded-lg bg-[var(--warn-bg)] px-4 py-3 text-sm text-[var(--warn)] transition-transform hover:scale-[1.01]"
            >
              <CircleAlert className="size-4 shrink-0" />
              <span className="flex-1 font-bold">{s.text}</span>
              <ArrowRight className="size-4" />
            </Link>
          ))}
        </div>
      )}

      {/* Shortcuts */}
      <div className="mb-8 grid grid-cols-1 gap-2 min-[420px]:grid-cols-2 lg:grid-cols-4 sm:gap-3">
        <Shortcut href="/payments" label="Payments due" sub={dues === undefined ? " " : dues === 0 ? "Nothing due" : `${dues} waiting`} icon={IndianRupee} cover="bg-linear-135 from-[#1ed760] to-[#127a38] text-black" />
        <Shortcut href="/quotes" label="Quotes & invoices" sub={stats ? `${stats.quotes_sent} sent` : " "} icon={FileText} cover="bg-linear-135 from-[#539df5] to-[#2a5ea8] text-white" />
        <Shortcut href="/customers" label="Customers" sub="Who owes what" icon={Users} cover="bg-linear-135 from-[#ffa42b] to-[#c2560c] text-black" />
        <Shortcut href="/rate-card" label="Rate card" sub={me ? `${me.rate_items} item${me.rate_items === 1 ? "" : "s"}` : " "} icon={ListChecks} cover="bg-linear-135 from-[#f3727f] to-[#a3243a] text-white" />
      </div>

      <ErrorNote error={error} />

      {/* Numbers */}
      <section className="mb-10">
        <SectionTitle>Your business</SectionTitle>
        <div className="grid grid-cols-2 gap-2 sm:gap-3 lg:grid-cols-4">
          <Stat label="Customers owe you" value={stats && inr(stats.amount_due)} hint={dues !== undefined ? `${dues} payment${dues === 1 ? "" : "s"} due` : undefined} href="/payments" accent />
          <Stat label="Collected · 30 days" value={stats && inr(stats.collected_30d)} />
          <Stat label="Quoted · 30 days" value={stats && inr(stats.quoted_30d)} hint={stats ? `${stats.quotes_sent} quotes sent in all` : undefined} />
          <Stat
            label="Quotes accepted"
            value={stats && (stats.accept_rate === null ? "—" : `${Math.round(stats.accept_rate * 100)}%`)}
            hint={stats ? `${stats.quotes_accepted} of ${stats.quotes_sent}` : undefined}
          />
        </div>
      </section>

      <div className="grid gap-10 lg:grid-cols-[1fr_340px] lg:gap-8">
        <section className="min-w-0">
          <SectionTitle action={<Link href="/quotes">Show all</Link>}>Recent quotes &amp; invoices</SectionTitle>
          {!recent ? <LoadingRows /> : recent.items.length === 0 ? (
            <Empty title="No quotes yet">Send a voice note with the items and sizes on WhatsApp. It will show up here.</Empty>
          ) : <QuoteList items={recent.items} />}
        </section>

        <aside className="space-y-8">
          <section>
            <SectionTitle action={<Link href="/payments">Open</Link>}>Payments due</SectionTitle>
            <div className="rounded-lg bg-card p-2">
              {!pay ? <div className="p-2"><LoadingRows rows={2} /></div> : pay.dues.length === 0 ? (
                <p className="p-3 text-sm text-muted-foreground">Nothing due right now.</p>
              ) : (
                <ul>
                  {pay.dues.slice(0, 5).map((d) => (
                    <li key={`${d.kind}-${d.ref_id}`}>
                      <Link href={`/quotes/${d.quote_id}`} className="flex items-center justify-between gap-3 rounded-md px-3 py-2.5 text-sm transition-colors hover:bg-surface-hover">
                        <div className="min-w-0">
                          <p className="truncate font-bold">{d.who}</p>
                          <p className="truncate text-xs text-muted-foreground">{d.label}</p>
                        </div>
                        <p className="shrink-0 font-bold tabular-nums">{inr(d.amount)}</p>
                      </Link>
                    </li>
                  ))}
                  <li className="px-3 pt-1 pb-2">
                    <Link href="/payments" className="text-sm font-bold text-brand-ink hover:underline">Mark payments received →</Link>
                  </li>
                </ul>
              )}
            </div>
          </section>

          <section>
            <SectionTitle>How fast you quote</SectionTitle>
            <dl className="space-y-1 rounded-lg bg-card p-2 text-sm">
              {[
                ["Voice note → sent to customer", stats ? minutes(stats.median_minutes_to_send) : "…"],
                ["Corrections per quote", stats ? String(stats.avg_corrections ?? "—") : "…"],
                ["Accepted → advance received", stats ? (stats.median_days_to_advance != null ? `${stats.median_days_to_advance} days` : "—") : "…"],
              ].map(([k, v]) => (
                <div key={k} className="flex justify-between gap-3 rounded-md px-3 py-2.5">
                  <dt className="text-muted-foreground">{k}</dt>
                  <dd className="font-bold tabular-nums">{v}</dd>
                </div>
              ))}
              {stats && stats.drafts_open > 0 && (
                <p className="mx-1 mb-1 rounded-md bg-[var(--warn-bg)] px-3 py-2 text-xs font-bold text-[var(--warn)]">
                  {stats.drafts_open} draft{stats.drafts_open > 1 ? "s" : ""} waiting for your ✅ on WhatsApp.
                </p>
              )}
            </dl>
          </section>
        </aside>
      </div>
    </>
  );
}
