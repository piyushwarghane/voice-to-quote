"use client";

import Link from "next/link";
import { Suspense } from "react";
import { useParams } from "next/navigation";
import useSWR from "swr";
import { ArrowLeft, Copy, FileDown, MessageCircleQuestion } from "lucide-react";
import { toast } from "sonner";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { ErrorNote, LoadingRows, StatusBadge } from "@/components/bits";
import { date, dateTime, fetcher, inr, num, phone, TEMPLATE_LABEL, type QuoteDetail } from "@/lib/api";

function Row({ label, value, strong }: { label: string; value: string; strong?: boolean }) {
  return (
    <div className={`flex justify-between gap-4 ${strong ? "border-t pt-2 text-base font-semibold" : "text-muted-foreground"}`}>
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
  const { data: q, error } = useSWR<QuoteDetail>(`/api/quotes/${id}`, fetcher);

  if (error) return <ErrorNote error={error} />;
  if (!q) return <LoadingRows rows={6} />;

  const noun = q.kind === "invoice" ? "Invoice" : "Quote";
  const t = q.totals;
  const timeline = [
    { label: "Made", at: q.created_at },
    { label: "Sent", at: q.sent_at },
    { label: "Seen", at: q.viewed_at },
    { label: q.kind === "invoice" ? "Paid" : "Accepted", at: q.kind === "invoice" ? q.paid_at : q.accepted_at },
  ].filter((e) => e.at);

  return (
    <>
      <Link href="/quotes" className="mb-4 inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" /> Quotes
      </Link>

      <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight sm:text-2xl">{noun} {q.number ?? "(draft)"}</h1>
            <StatusBadge status={q.status} />
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            {q.customer_name || "No customer name"}
            {q.customer_phone && ` · ${phone(q.customer_phone)}`}
            {q.site_address && ` · ${q.site_address}`}
          </p>
          {q.parent && (
            <p className="mt-1 text-sm text-muted-foreground">
              {q.parent.milestone} ({q.parent.percent}%) of{" "}
              <Link className="text-primary hover:underline" href={`/quotes/${q.parent.quote_id}`}>quote {q.parent.number}</Link>
            </p>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          {q.has_pdf && (
            <a className={buttonVariants({ variant: "outline" })} href={`/api/quotes/${q.id}/pdf`} target="_blank" rel="noreferrer">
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
        </div>
      </div>

      {q.status === "awaiting_confirm" && (
        <div className="mb-5 rounded-xl border border-[var(--warn)]/30 bg-[var(--warn-bg)] p-4 text-sm text-[var(--warn)]">
          <p className="font-medium">This draft is waiting for you on WhatsApp.</p>
          <p className="mt-0.5">Reply there to correct it, then tap ✅ to confirm. Nothing reaches the customer until you tap send.</p>
          {q.questions.length > 0 && (
            <ul className="mt-2 list-inside list-disc">
              {q.questions.map((x, i) => <li key={i}>{x}</li>)}
            </ul>
          )}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-[1fr_320px]">
        <div className="space-y-6">
          <Card>
            <CardContent className="px-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="pl-4">Item</TableHead>
                    <TableHead className="text-right">Qty</TableHead>
                    <TableHead className="text-right">Rate</TableHead>
                    <TableHead className="text-right">GST</TableHead>
                    <TableHead className="pr-4 text-right">Amount</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {q.lines.map((ln, i) => (
                    <TableRow key={i}>
                      <TableCell className="max-w-[260px] pl-4 whitespace-normal">
                        <p className="font-medium">{ln.description}</p>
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
                      <TableCell className="pr-4 text-right font-medium tabular-nums">{inr(ln.amount)}</TableCell>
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
                        <p className="font-medium">{m.seq}. {m.name} <span className="font-normal text-muted-foreground">({m.percent}%)</span></p>
                        <p className="text-xs text-muted-foreground">
                          {m.invoice ? (
                            <>Invoice <Link className="text-primary hover:underline" href={`/quotes/${m.invoice.id}`}>{m.invoice.number ?? "draft"}</Link></>
                          ) : "No invoice yet"}
                          {m.paid_at && ` · paid ${date(m.paid_at)}`}
                        </p>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        <span className="tabular-nums">{inr(m.amount)}</span>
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
              </ul>
              {q.messages.length > 0 && (
                <div className="border-t pt-3">
                  <p className="mb-1.5 text-xs font-medium text-muted-foreground">WhatsApp messages to the customer</p>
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
    </>
  );
}
