"use client";

import Link from "next/link";
import { Suspense, useState } from "react";
import { useParams } from "next/navigation";
import useSWR, { useSWRConfig } from "swr";
import { ArrowLeft, Copy, FileDown, MessageCircleQuestion, RotateCcw, XCircle } from "lucide-react";
import { toast } from "sonner";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ErrorNote, LoadingRows, StatusBadge } from "@/components/bits";
import { DocCover } from "@/components/quote-list";
import { date, dateTime, fetcher, inr, num, phone, send, TEMPLATE_LABEL, type QuoteDetail } from "@/lib/api";

function Row({ label, value, strong }: { label: string; value: string; strong?: boolean }) {
  return (
    <div className={`flex justify-between gap-4 ${strong ? "mt-2 border-t pt-3 text-lg font-extrabold" : "text-muted-foreground"}`}>
      <span>{label}</span>
      <span className={`tabular-nums ${strong ? "" : "text-foreground"}`}>{value}</span>
    </div>
  );
}

export default function QuoteDetailPage() {
  return (
    <Suspense fallback={<LoadingRows rows={6} />}>
      <QuoteDetail />
    </Suspense>
  );
}

function QuoteDetail() {
  const { id } = useParams<{ id: string }>();
  const { data: q, error, mutate } = useSWR<QuoteDetail>(`/api/quotes/${id}`, fetcher);
  const { mutate: mutateAll } = useSWRConfig();
  const [confirmReject, setConfirmReject] = useState(false);
  const [busy, setBusy] = useState(false);

  async function act(action: "reject" | "renew") {
    setBusy(true);
    try {
      await send("POST", `/api/quotes/${id}/${action}`);
      toast.success(action === "reject" ? "Marked as rejected. Reminders stopped." : "Renewed. The customer can accept again.");
      setConfirmReject(false);
      await mutate();
      mutateAll((key) => typeof key === "string" && (key.startsWith("/api/quotes") || key === "/api/stats"));
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Could not update the quote");
    } finally {
      setBusy(false);
    }
  }

  if (error) return <ErrorNote error={error} />;
  if (!q) return <LoadingRows rows={6} />;

  const noun = q.kind === "invoice" ? "Invoice" : q.kind === "estimate" ? "Estimate" : "Quote";
  const t = q.totals;
  const timeline = [
    { label: "Made", at: q.created_at },
    { label: "Sent", at: q.sent_at },
    { label: "Seen", at: q.viewed_at },
    { label: q.kind === "invoice" ? "Paid" : "Accepted", at: q.kind === "invoice" ? q.paid_at : q.accepted_at },
    { label: "Expired", at: q.expired_at },
    { label: q.rejected_by === "customer" ? "Declined by customer" : "Marked rejected", at: q.rejected_at },
  ].filter((e) => e.at);
  const open = q.status === "sent" || q.status === "viewed";

  return (
    <>
      <Link href="/quotes" className="mb-5 inline-flex h-9 items-center gap-1.5 rounded-full bg-foreground/10 pr-4 pl-3 text-sm font-bold transition-colors hover:bg-foreground/20">
        <ArrowLeft className="size-4" /> Quotes
      </Link>

      <div className="mb-8 flex flex-col gap-5 sm:flex-row sm:items-end">
        <DocCover kind={q.kind} className="size-28 rounded-lg shadow-float sm:size-40 [&_svg]:size-12 sm:[&_svg]:size-16" />
        <div className="min-w-0 flex-1">
          <p className="text-xs font-bold tracking-wider uppercase">{noun}</p>
          <h1 className="mt-1 text-3xl font-extrabold tracking-tight break-words sm:text-5xl">{q.number ?? "Draft"}</h1>
          <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="text-2xl font-extrabold tabular-nums">{inr(t.grand_total)}</span>
            <StatusBadge status={q.status} />
          </div>
          <p className="mt-2 text-sm text-muted-foreground">
            <span className="font-bold text-foreground">{q.customer_name || "No customer name"}</span>
            {q.customer_phone && ` · ${phone(q.customer_phone)}`}
            {q.site_address && ` · ${q.site_address}`}
          </p>
          {q.parent && (
            <p className="mt-1 text-sm text-muted-foreground">
              {q.parent.milestone} ({q.parent.percent}%) of{" "}
              <Link className="font-bold text-brand-ink hover:underline" href={`/quotes/${q.parent.quote_id}`}>quote {q.parent.number}</Link>
            </p>
          )}
        </div>
        <div className="flex flex-wrap gap-2 sm:pb-1">
          {q.has_pdf && (
            <a className={buttonVariants({ variant: "default" })} href={`/api/quotes/${q.id}/pdf`} target="_blank" rel="noreferrer">
              <FileDown /> PDF
            </a>
          )}
          {q.pay_url && (
            <Button
              variant="outline"
              onClick={() => navigator.clipboard.writeText(q.pay_url!).then(() => toast.success("Pay link copied"))}
            >
              <Copy /> Pay link
            </Button>
          )}
          {q.can_renew && (
            <Button disabled={busy} onClick={() => act("renew")}>
              <RotateCcw /> Renew
            </Button>
          )}
          {q.can_reject && (
            <Button variant="outline" disabled={busy} onClick={() => setConfirmReject(true)}>
              <XCircle /> Mark rejected
            </Button>
          )}
        </div>
      </div>

      {q.status === "awaiting_confirm" && (
        <div className="mb-6 rounded-lg bg-[var(--warn-bg)] p-4 text-sm text-[var(--warn)]">
          <p className="font-bold">This draft is waiting for you on WhatsApp.</p>
          <p className="mt-0.5">Reply there to correct it, then tap ✅ to confirm. Nothing reaches the customer until you tap send.</p>
          {q.questions.length > 0 && (
            <ul className="mt-2 list-inside list-disc">
              {q.questions.map((x, i) => <li key={i}>{x}</li>)}
            </ul>
          )}
        </div>
      )}

      {q.status === "rejected" && (
        <div className="mb-6 rounded-lg bg-destructive/10 p-4 text-sm text-destructive">
          <p className="font-bold">
            {q.rejected_by === "customer" ? "The customer said they are not interested" : "You marked this quote as rejected"}
            {q.rejected_at && ` on ${date(q.rejected_at)}`}.
          </p>
          {q.reject_reason && <p className="mt-0.5">Reason: {q.reject_reason}</p>}
          <p className="mt-0.5">Reminders have stopped. If they change their mind, tap Renew: their Accept button and pay link work again.</p>
        </div>
      )}
      {q.status === "expired" && (
        <div className="mb-6 rounded-lg bg-muted p-4 text-sm text-muted-foreground">
          <p className="font-bold text-foreground">This quote expired{q.expired_at && ` on ${date(q.expired_at)}`} without an answer.</p>
          <p className="mt-0.5">Reminders have stopped. Still talking to the customer? Tap Renew: their Accept button and pay link work again.</p>
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-[1fr_320px] lg:gap-8">
        <div className="space-y-6">
          <Card>
            <CardContent className="px-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="pl-5">Item</TableHead>
                    <TableHead className="text-right">Qty</TableHead>
                    <TableHead className="text-right">Rate</TableHead>
                    <TableHead className="text-right">GST</TableHead>
                    <TableHead className="pr-5 text-right">Amount</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {q.lines.map((ln, i) => (
                    <TableRow key={i}>
                      <TableCell className="max-w-[260px] pl-5 whitespace-normal">
                        <p className="font-bold">{ln.description}</p>
                        {ln.hsn_sac && <p className="text-xs text-muted-foreground">HSN/SAC {ln.hsn_sac}</p>}
                        {ln.problem && (
                          <p className="mt-0.5 flex items-start gap-1 text-xs text-[var(--warn)]">
                            <MessageCircleQuestion className="mt-px size-3.5 shrink-0" />{ln.problem}
                          </p>
                        )}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{ln.qty ? `${num(ln.qty)} ${ln.uom ?? ""}` : "—"}</TableCell>
                      <TableCell className="text-right tabular-nums">{inr(ln.rate)}</TableCell>
                      <TableCell className="text-right tabular-nums">{t.doc_type === "tax_invoice" ? `${num(ln.gst_rate)}%` : "—"}</TableCell>
                      <TableCell className="pr-5 text-right font-bold tabular-nums">{inr(ln.amount)}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>

          {q.milestones.length > 0 && (
            <Card>
              <CardHeader><CardTitle>Payment schedule</CardTitle></CardHeader>
              <CardContent>
                <ol className="space-y-3">
                  {q.milestones.map((m) => (
                    <li key={m.id} className="flex items-center justify-between gap-3 text-sm">
                      <div className="min-w-0">
                        <p className="font-bold">{m.seq}. {m.name} <span className="font-normal text-muted-foreground">({m.percent}%)</span></p>
                        <p className="text-xs text-muted-foreground">
                          {m.invoice ? (
                            <>Invoice <Link className="font-bold text-brand-ink hover:underline" href={`/quotes/${m.invoice.id}`}>{m.invoice.number ?? "draft"}</Link></>
                          ) : "No invoice yet"}
                          {m.paid_at && ` · paid ${date(m.paid_at)}`}
                          {m.status !== "paid" && Number(m.received) > 0 && ` · ${inr(m.received)} received`}
                          {m.receipts.map((r) => (
                            <span key={r.id}>
                              {" · "}
                              <a className="font-bold text-brand-ink hover:underline" href={`/api/receipts/${r.id}/pdf`} target="_blank" rel="noreferrer">
                                Receipt {r.number}{m.receipts.length > 1 && ` (${inr(r.amount)})`}
                              </a>
                            </span>
                          ))}
                        </p>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        <span className="font-bold tabular-nums">{inr(m.amount)}</span>
                        <StatusBadge status={m.status} />
                      </div>
                    </li>
                  ))}
                </ol>
              </CardContent>
            </Card>
          )}

          {q.transcript && (
            <Card>
              <CardHeader><CardTitle>What you said</CardTitle></CardHeader>
              <CardContent><p className="text-sm whitespace-pre-wrap text-muted-foreground">{q.transcript}</p></CardContent>
            </Card>
          )}
        </div>

        <aside className="space-y-6">
          <Card>
            <CardHeader><CardTitle>{t.doc_type === "tax_invoice" ? "Totals" : "Totals (bill of supply)"}</CardTitle></CardHeader>
            <CardContent className="space-y-1.5 text-sm">
              <Row label="Subtotal" value={inr(t.subtotal)} />
              {t.inter_state ? <Row label="IGST" value={inr(t.igst)} /> : t.doc_type === "tax_invoice" && (
                <>
                  <Row label="CGST" value={inr(t.cgst)} />
                  <Row label="SGST" value={inr(t.sgst)} />
                </>
              )}
              {Number(t.round_off) !== 0 && <Row label="Round off" value={inr(t.round_off)} />}
              <Row label="Total" value={inr(t.grand_total)} strong />
              {q.site_state && <p className="pt-1 text-xs text-muted-foreground">Place of supply: {q.site_state}</p>}
              {q.customer_gstin && <p className="text-xs text-muted-foreground">Customer GSTIN: {q.customer_gstin}</p>}
            </CardContent>
          </Card>

          <Card>
            <CardHeader><CardTitle>Activity</CardTitle></CardHeader>
            <CardContent className="space-y-3 text-sm">
              <ul className="space-y-1.5">
                {timeline.map((e) => (
                  <li key={e.label} className="flex justify-between gap-3">
                    <span className="text-muted-foreground">{e.label}</span><span>{dateTime(e.at)}</span>
                  </li>
                ))}
                {open && q.expires_at && (
                  <li className="flex justify-between gap-3">
                    <span className="text-muted-foreground">Valid until</span><span>{date(q.expires_at)}</span>
                  </li>
                )}
              </ul>
              {q.messages.length > 0 && (
                <div className="border-t pt-3">
                  <p className="mb-2 text-[11px] font-bold tracking-wider text-muted-foreground uppercase">WhatsApp messages to the customer</p>
                  <ul className="space-y-1.5">
                    {q.messages.map((m, i) => (
                      <li key={i} className="flex items-center justify-between gap-3">
                        <span>{TEMPLATE_LABEL[m.template ?? ""] ?? m.template ?? "Message"} <span className="text-xs text-muted-foreground">{dateTime(m.created_at)}</span></span>
                        <StatusBadge status={m.status === "accepted" ? "sent" : m.status} />
                      </li>
                    ))}
                  </ul>
                  {q.messages.some((m) => m.error) && (
                    <p className="mt-2 text-xs text-destructive">{q.messages.find((m) => m.error)?.error}</p>
                  )}
                </div>
              )}
              {q.readbacks > 1 && <p className="text-xs text-muted-foreground">Corrected {q.readbacks - 1} time{q.readbacks > 2 ? "s" : ""} before confirming.</p>}
            </CardContent>
          </Card>
        </aside>
      </div>
      <Dialog open={confirmReject} onOpenChange={setConfirmReject}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Mark as rejected?</DialogTitle>
            <DialogDescription>
              {q.customer_name || "The customer"} said no to quote {q.number}. Reminders to them stop. Nothing is sent to the customer,
              and you can renew it later.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmReject(false)}>Keep it open</Button>
            <Button disabled={busy} onClick={() => act("reject")}>{busy ? "Saving…" : "Yes, rejected"}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
