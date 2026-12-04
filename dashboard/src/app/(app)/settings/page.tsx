"use client";

import { useState } from "react";
import useSWR from "swr";
import { Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { ErrorNote, LoadingRows, NativeSelect, PageHeader } from "@/components/bits";
import { cn } from "@/lib/utils";
import { fetcher, phone, send, type MilestoneSetting, type Profile } from "@/lib/api";

type Mode = "full" | "advance" | "stages";
type Stage = { name: string; percent: string; aliases: string };

const DEFAULT_STAGES: Stage[] = [
  { name: "Advance", percent: "40", aliases: "" },
  { name: "Material delivery", percent: "40", aliases: "carcass, material" },
  { name: "Handover", percent: "20", aliases: "balance, final" },
];

function Field({ label, hint, children, className }: { label: string; hint?: string; children: React.ReactNode; className?: string }) {
  return (
    <div className={cn("space-y-1.5", className)}>
      <Label>{label}</Label>
      {children}
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}

export default function SettingsPage() {
  const { data, error, mutate } = useSWR<Profile>("/api/settings", fetcher, { revalidateOnFocus: false });
  if (error) return <ErrorNote error={error} />;
  if (!data) return <LoadingRows rows={6} />;
  return <SettingsForm initial={data} onSaved={(p) => mutate({ ...p, states: data.states }, { revalidate: false })} />;
}

function SettingsForm({ initial, onSaved }: { initial: Profile; onSaved: (p: Profile) => void }) {
  const data = initial;
  const [f, setF] = useState<Profile>(initial);
  const [mode, setMode] = useState<Mode>(initial.milestones?.length ? "stages" : initial.advance_percent ? "advance" : "full");
  const [stages, setStages] = useState<Stage[]>(
    initial.milestones?.length
      ? initial.milestones.map((m) => ({ name: m.name, percent: m.percent, aliases: m.aliases.join(", ") }))
      : DEFAULT_STAGES,
  );
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<unknown>(null);

  const set = <K extends keyof Profile>(k: K, v: Profile[K]) => setF({ ...f, [k]: v });
  const stageTotal = stages.reduce((s, x) => s + (Number(x.percent) || 0), 0);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    setSaveError(null);
    const milestones: MilestoneSetting[] | null = mode === "stages"
      ? stages.map((s) => ({ name: s.name.trim(), percent: s.percent, aliases: s.aliases.split(",").map((a) => a.trim()).filter(Boolean) }))
      : [];
    try {
      const saved = await send<Profile>("PUT", "/api/settings", {
        business_name: f.business_name, owner_name: f.owner_name, address: f.address,
        gstin: f.gst_scheme === "regular" ? (f.gstin ?? "") : (f.gstin || null),
        state_code: f.state_code, gst_scheme: f.gst_scheme, upi_vpa: f.upi_vpa ?? "", language: f.language,
        advance_percent: mode === "advance" ? f.advance_percent : null,
        milestones,
      });
      onSaved(saved);
      toast.success("Settings saved");
    } catch (err) {
      setSaveError(err);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={save}>
      <PageHeader title="Settings" subtitle={`Logged in as ${phone(f.wa_phone)}`} />
      <div className="grid max-w-3xl gap-4 sm:gap-6">
        <Card>
          <CardHeader>
            <CardTitle>Business</CardTitle>
            <CardDescription>Printed on every quote and invoice.</CardDescription>
          </CardHeader>
          <CardContent className="grid gap-4 sm:grid-cols-2">
            <Field label="Business name"><Input value={f.business_name} onChange={(e) => set("business_name", e.target.value)} required /></Field>
            <Field label="Your name"><Input value={f.owner_name} onChange={(e) => set("owner_name", e.target.value)} /></Field>
            <Field label="Address" className="sm:col-span-2"><Textarea rows={2} value={f.address} onChange={(e) => set("address", e.target.value)} /></Field>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>GST</CardTitle>
            <CardDescription>Regular: tax invoice with CGST/SGST (IGST for sites in another state). Composition or unregistered: bill of supply, no GST.</CardDescription>
          </CardHeader>
          <CardContent className="grid gap-4 sm:grid-cols-2">
            <Field label="GST scheme">
              <NativeSelect value={f.gst_scheme} onChange={(e) => set("gst_scheme", e.target.value as Profile["gst_scheme"])} className="w-full">
                <option value="regular">Regular</option>
                <option value="composition">Composition</option>
                <option value="unregistered">Not registered</option>
              </NativeSelect>
            </Field>
            <Field label="State">
              <NativeSelect value={f.state_code} onChange={(e) => set("state_code", e.target.value)} className="w-full">
                {(data?.states ?? []).map((s) => <option key={s.code} value={s.code}>{s.name} ({s.code})</option>)}
              </NativeSelect>
            </Field>
            <Field label="GSTIN" hint={f.gst_scheme === "regular" ? "Required for a regular scheme." : "Optional."} className="sm:col-span-2">
              <Input value={f.gstin ?? ""} onChange={(e) => set("gstin", e.target.value.toUpperCase())} placeholder="27ABCDE1234F1Z5" maxLength={15} className="font-mono uppercase" />
            </Field>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Getting paid</CardTitle>
            <CardDescription>Customers pay to your own UPI ID from the link in their WhatsApp message. No fees.</CardDescription>
          </CardHeader>
          <CardContent className="grid gap-5">
            <Field
              label="UPI ID"
              hint="e.g. 9876543210@ybl or yourname@okhdfcbank. A business UPI ID (PhonePe Business, Google Pay for Business, Paytm for Business, BharatPe: all free) works best. Some apps block link payments to a personal UPI ID, so those customers have to scan the QR instead."
            >
              <Input value={f.upi_vpa ?? ""} onChange={(e) => set("upi_vpa", e.target.value.trim())} placeholder="name@bank" className="max-w-sm" />
            </Field>

            <div className="space-y-2">
              <Label>Payment schedule for new quotes</Label>
              <div className="grid gap-2 sm:grid-cols-3">
                {([
                  ["full", "One payment", "Full amount on acceptance"],
                  ["advance", "Advance + balance", "e.g. 40% now, rest later"],
                  ["stages", "Stages", "Your own milestones"],
                ] as const).map(([m, title, sub]) => (
                  <button
                    type="button"
                    key={m}
                    onClick={() => setMode(m)}
                    className={cn(
                      "rounded-lg border-2 border-transparent bg-secondary p-3 text-left text-sm transition-colors hover:bg-surface-hover",
                      mode === m && "border-primary bg-primary/10 hover:bg-primary/10",
                    )}
                  >
                    <p className="font-bold">{title}</p>
                    <p className="text-xs text-muted-foreground">{sub}</p>
                  </button>
                ))}
              </div>
            </div>

            {mode === "advance" && (
              <Field label="Advance %" hint="Asked on the customer's pay link when they accept.">
                <Input inputMode="decimal" value={f.advance_percent ?? ""} onChange={(e) => set("advance_percent", e.target.value)} placeholder="40" className="w-28" required />
              </Field>
            )}

            {mode === "stages" && (
              <div className="space-y-2">
                <div className="hidden grid-cols-[1fr_80px_1fr_32px] gap-2 px-4 text-[11px] font-bold tracking-wider text-muted-foreground uppercase sm:grid">
                  <span>Stage</span><span className="text-right">%</span><span>Words you use for it</span><span />
                </div>
                {stages.map((s, i) => (
                  <div key={i} className="grid grid-cols-[1fr_80px_32px] items-center gap-2 sm:grid-cols-[1fr_80px_1fr_32px]">
                    <Input value={s.name} maxLength={40} onChange={(e) => setStages(stages.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))} placeholder="Stage name" required />
                    <Input inputMode="decimal" value={s.percent} onChange={(e) => setStages(stages.map((x, j) => (j === i ? { ...x, percent: e.target.value } : x)))} className="text-right" required />
                    <Input value={s.aliases} onChange={(e) => setStages(stages.map((x, j) => (j === i ? { ...x, aliases: e.target.value } : x)))} placeholder="optional, e.g. carcass, material" className="col-span-2 row-start-2 sm:col-span-1 sm:row-start-auto" />
                    <Button type="button" variant="ghost" size="icon-sm" aria-label="Remove stage" disabled={stages.length <= 1}
                      onClick={() => setStages(stages.filter((_, j) => j !== i))}>
                      <Trash2 className="text-muted-foreground" />
                    </Button>
                  </div>
                ))}
                <div className="flex items-center justify-between">
                  <Button type="button" variant="outline" size="sm" disabled={stages.length >= 6}
                    onClick={() => setStages([...stages, { name: "", percent: "", aliases: "" }])}>
                    <Plus /> Add stage
                  </Button>
                  <p className={cn("text-sm tabular-nums", stageTotal === 100 ? "text-muted-foreground" : "font-medium text-destructive")}>
                    Total {stageTotal}%{stageTotal !== 100 && " (must be 100)"}
                  </p>
                </div>
                <p className="text-xs text-muted-foreground">
                  When a stage is done, say it on WhatsApp (e.g. &quot;carcass ho gaya&quot;) and the bot makes that stage&apos;s invoice.
                  Quotes already confirmed keep their old schedule.
                </p>
              </div>
            )}
          </CardContent>
        </Card>

        <ErrorNote error={saveError} />
        <div className="sticky bottom-20 flex justify-end md:bottom-4">
          <Button type="submit" size="lg" className="shadow-float" disabled={saving || (mode === "stages" && stageTotal !== 100)}>{saving ? "Saving…" : "Save settings"}</Button>
        </div>
      </div>
    </form>
  );
}
