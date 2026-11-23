"use client";

import Link from "next/link";
import { useState } from "react";
import useSWR, { useSWRConfig } from "swr";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Empty, ErrorNote, LoadingRows, PageHeader } from "@/components/bits";
import { date, fetcher, inr, send, type Payments } from "@/lib/api";

type Due = Payments["dues"][number];

export default function PaymentsPage() {
  const { data, error, mutate } = useSWR<Payments>("/api/payments", fetcher);
  const { mutate: mutateAll } = useSWRConfig();
  const [confirming, setConfirming] = useState<Due | null>(null);
  const [busy, setBusy] = useState(false);

  async function markPaid(d: Due) {
    setBusy(true);
    try {
      await send("POST", `/api/payments/${d.kind}/${d.ref_id}/paid`);
      toast.success(`${d.who}: ${inr(d.amount)} marked as received`);
      setConfirming(null);
      await mutate();
      mutateAll("/api/stats");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not mark as paid");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Payments"
        subtitle={data ? <>Customers owe you <span className="font-semibold text-foreground">{inr(data.total_due)}</span></> : " "}
      />
      <ErrorNote error={error} />
      {!data ? <LoadingRows rows={5} /> : (
        <div className="grid gap-6 lg:grid-cols-[1fr_360px]">
          <section>
            <h2 className="text-sm font-semibold">Next payment on each job</h2>
            <p className="mb-2 text-xs text-muted-foreground">Invoices you sent, and the next stage of each accepted quote.</p>
            {data.dues.length === 0 ? (
              <Empty title="Nothing due">When a customer accepts a quote or you send an invoice, it shows up here.</Empty>
            ) : (
              <ul className="divide-y overflow-hidden rounded-xl border bg-card">
                {data.dues.map((d) => (
                  <li key={`${d.kind}-${d.ref_id}`} className="flex flex-wrap items-center gap-3 px-4 py-3">
                    <div className="min-w-0 flex-1">
                      <p className="truncate font-medium">{d.who}</p>
                      <p className="truncate text-xs text-muted-foreground">
                        <Link href={`/quotes/${d.quote_id}`} className="hover:underline">{d.label}</Link>
                        {d.since && ` · since ${date(d.since)}`}
                      </p>
                    </div>
                    <p className="font-semibold tabular-nums">{inr(d.amount)}</p>
                    <Button size="sm" variant="outline" onClick={() => setConfirming(d)}>Received</Button>
                  </li>
                ))}
              </ul>
            )}
            <p className="mt-2 text-xs text-muted-foreground">
              Marking a payment as received stops its WhatsApp reminders. The customer is not messaged.
            </p>

            {data.upcoming.length > 0 && (
              <>
                <h2 className="mt-8 mb-2 text-sm font-semibold">Later stages (when the work is done)</h2>
                <ul className="divide-y overflow-hidden rounded-xl border bg-card">
                  {data.upcoming.map((u) => (
                    <li key={u.milestone_id} className="flex items-center gap-3 px-4 py-3 text-sm">
                      <div className="min-w-0 flex-1">
                        <p className="truncate font-medium">{u.who}</p>
                        <p className="truncate text-xs text-muted-foreground">
                          {u.name} {u.percent}% · <Link href={`/quotes/${u.quote_id}`} className="hover:underline">quote {u.quote_number}</Link>
                        </p>
                      </div>
                      <p className="tabular-nums">{inr(u.amount)}</p>
                    </li>
                  ))}
                </ul>
                <p className="mt-2 text-xs text-muted-foreground">
                  Tell the bot on WhatsApp when a stage is done (e.g. &quot;carcass ho gaya&quot;) and it will make the invoice.
                </p>
              </>
            )}
          </section>

          <aside>
            <Card size="sm">
              <CardHeader><CardTitle>Received recently</CardTitle></CardHeader>
              <CardContent>
                {data.recent_paid.length === 0 ? <p className="text-sm text-muted-foreground">No payments marked yet.</p> : (
                  <ul className="space-y-2.5 text-sm">
                    {data.recent_paid.map((r, i) => (
                      <li key={i} className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <p className="truncate font-medium">{r.who}</p>
                          <p className="truncate text-xs text-muted-foreground">{r.label} · {date(r.paid_at)}</p>
                        </div>
                        <p className="shrink-0 tabular-nums text-[var(--good)]">{inr(r.amount)}</p>
                      </li>
                    ))}
                  </ul>
                )}
              </CardContent>
            </Card>
          </aside>
        </div>
      )}

      <Dialog open={confirming !== null} onOpenChange={(open) => !open && setConfirming(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Payment received?</DialogTitle>
            <DialogDescription>
              {confirming && <>{confirming.who}, {confirming.label}: <span className="font-semibold text-foreground">{inr(confirming.amount)}</span>. Reminders for it will stop.</>}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirming(null)}>Not yet</Button>
            <Button disabled={busy} onClick={() => confirming && markPaid(confirming)}>{busy ? "Saving…" : "Yes, received"}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
