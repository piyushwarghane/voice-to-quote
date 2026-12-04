"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import { Download, Plus, Search, Trash2, Upload, X } from "lucide-react";
import { toast } from "sonner";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Empty, ErrorNote, LoadingRows, NativeSelect, PageHeader } from "@/components/bits";
import { cn } from "@/lib/utils";
import { ApiError, fetcher, send, upload, type RateRow, type RowError } from "@/lib/api";

type Card = { items: RateRow[]; uoms: string[] };
type EditRow = Omit<RateRow, "aliases"> & { key: string; aliases: string };

let nextKey = 0;
const toEdit = (r: RateRow): EditRow => ({ ...r, key: `r${nextKey++}`, aliases: r.aliases.join(", ") });
const toApi = (r: EditRow): RateRow => ({
  id: r.id, name: r.name, category: r.category, uom: r.uom, rate: r.rate, hsn_sac: r.hsn_sac, gst_rate: r.gst_rate,
  aliases: r.aliases.split(",").map((a) => a.trim()).filter(Boolean),
  // Suggested names the contractor kept (only removal is possible); new rows get theirs after saving.
  ...(r.id !== null && r.auto_aliases ? { auto_aliases: r.auto_aliases } : {}),
});
const blank = (): EditRow => toEdit({ id: null, name: "", aliases: [], category: "", uom: "nos", rate: "", hsn_sac: "", gst_rate: "18" });
const sameItem = (a: { name: string; uom: string }, b: { name: string; uom: string }) =>
  a.name.trim().toLowerCase() === b.name.trim().toLowerCase() && a.uom === b.uom;

const UOM_LABEL: Record<string, string> = {
  sqft: "sq ft", sqm: "sq m", rft: "running ft", rmt: "running m", nos: "nos", point: "point", kw: "kW", kg: "kg", lumpsum: "lump sum",
};

export default function RateCardPage() {
  const { data, error, mutate } = useSWR<Card>("/api/rate-card", fetcher, { revalidateOnFocus: false });
  const serverRows = useMemo(() => data?.items.map(toEdit) ?? null, [data]);
  const [draft, setDraft] = useState<EditRow[] | null>(null); // unsaved edits; null = showing the server copy
  const rows = draft ?? serverRows;
  const dirty = draft !== null;
  const [errors, setErrors] = useState<Record<string, Record<string, string>>>({});
  const [saving, setSaving] = useState(false);
  const [filter, setFilter] = useState("");
  const [imported, setImported] = useState<RateRow[] | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const shown = useMemo(() => {
    const s = filter.trim().toLowerCase();
    if (!rows || !s) return rows ?? [];
    return rows.filter((r) =>
      [r.name, r.aliases, (r.auto_aliases ?? []).join(" "), r.category, r.hsn_sac].some((v) => v.toLowerCase().includes(s)),
    );
  }, [rows, filter]);

  function change(fn: (rs: EditRow[]) => EditRow[]) {
    setDraft((d) => fn(d ?? serverRows ?? []));
  }

  function edit(key: string, field: keyof EditRow, value: string) {
    change((rs) => rs.map((r) => (r.key === key ? { ...r, [field]: value } : r)));
    setErrors((e) => {
      if (!e[key]?.[field]) return e;
      const rest = { ...e[key] };
      delete rest[field];
      return { ...e, [key]: rest };
    });
  }

  function add() {
    setFilter("");
    change((rs) => [blank(), ...rs]);
  }

  function remove(key: string) {
    change((rs) => rs.filter((r) => r.key !== key));
  }

  function removeAuto(key: string, alias: string) {
    change((rs) => rs.map((r) => (r.key === key ? { ...r, auto_aliases: (r.auto_aliases ?? []).filter((a) => a !== alias) } : r)));
  }

  function discard() {
    setDraft(null);
    setErrors({});
  }

  async function save() {
    if (!rows) return;
    setSaving(true);
    setErrors({});
    try {
      const saved = await send<Card>("PUT", "/api/rate-card", { items: rows.map(toApi) });
      await mutate(saved, { revalidate: false });
      setDraft(null);
      toast.success(`Rate card saved (${saved.items.length} items)`);
    } catch (e) {
      if (e instanceof ApiError && e.errors) {
        const byKey: Record<string, Record<string, string>> = {};
        e.errors.forEach((er: RowError) => {
          const key = rows[er.row]?.key;
          if (key) (byKey[key] ??= {})[er.field] = er.message;
        });
        setErrors(byKey);
        setFilter("");
        toast.error(`${Object.keys(byKey).length} row(s) need fixing`);
      } else {
        toast.error(e instanceof Error ? e.message : "Could not save");
      }
    } finally {
      setSaving(false);
    }
  }

  async function onFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    try {
      const res = await upload<{ items: RateRow[] }>("/api/rate-card/parse-csv", file);
      setImported(res.items);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not read the CSV");
    }
  }

  function applyImport(mode: "merge" | "replace") {
    if (!imported || !rows) return;
    if (mode === "replace") {
      // Keep ids of rows that match by name + unit, so drafts keep pointing at them
      setDraft(imported.map((r) => toEdit({ ...r, id: rows.find((x) => sameItem(x, r))?.id ?? null })));
    } else {
      const next = [...rows];
      for (const r of imported) {
        const i = next.findIndex((x) => sameItem(x, r));
        if (i >= 0) next[i] = { ...toEdit(r), id: next[i].id, key: next[i].key };
        else next.unshift(toEdit(r));
      }
      setDraft(next);
    }
    setImported(null);
    toast.info("Imported. Check the rows, then press Save.");
  }

  const errCount = Object.values(errors).filter((e) => Object.keys(e).length).length;

  return (
    <>
      <PageHeader
        title="Rate card"
        subtitle="Your rates before GST. Voice notes are priced only from this list (or a price you say out loud)."
        actions={
          <>
            <input ref={fileRef} type="file" accept=".csv,text/csv" className="hidden" onChange={onFile} />
            <Button variant="outline" onClick={() => fileRef.current?.click()}><Upload /> Import CSV</Button>
            <a className={buttonVariants({ variant: "outline" })} href="/api/rate-card.csv"><Download /> Export</a>
          </>
        }
      />
      <ErrorNote error={error} />

      <div className="sticky top-14 z-10 -mx-4 mb-3 flex flex-wrap items-center gap-2 bg-background/90 px-4 py-2.5 backdrop-blur-md sm:-mx-6 sm:px-6 md:top-0 md:-mx-8 md:px-8">
        <div className="relative min-w-40 flex-1">
          <Search className="pointer-events-none absolute top-1/2 left-4 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Find an item" className="pl-10" />
        </div>
        <Button variant="outline" onClick={add}><Plus /> Add item</Button>
        {dirty && <Button variant="ghost" onClick={discard}>Discard</Button>}
        <Button onClick={save} disabled={!dirty || saving}>{saving ? "Saving…" : dirty ? "Save changes" : "Saved"}</Button>
      </div>
      {errCount > 0 && <p className="mb-3 text-sm text-destructive">{errCount} row(s) have problems, highlighted in red below.</p>}

      {!rows ? <LoadingRows rows={8} /> : rows.length === 0 ? (
        <Empty title="Your rate card is empty">
          Add items one by one, import a CSV (columns: name, aliases, category, uom, rate, hsn_sac, gst_rate), or send photos of old
          quotes on WhatsApp with &quot;rate card banao&quot;.
        </Empty>
      ) : (
        <div className="scrollbar-thin overflow-x-auto rounded-lg bg-card">
          <table className="w-full min-w-[920px] text-sm">
            <thead className="border-b text-left text-[11px] tracking-wider text-muted-foreground uppercase">
              <tr>
                <th className="px-3 py-3 font-bold">Item</th>
                <th className="px-2 py-3 font-bold">Other names (what you say)</th>
                <th className="px-2 py-3 font-bold">Category</th>
                <th className="px-2 py-3 font-bold">Unit</th>
                <th className="px-2 py-3 text-right font-bold">Rate ₹</th>
                <th className="px-2 py-3 font-bold">HSN/SAC</th>
                <th className="px-2 py-3 text-right font-bold">GST %</th>
                <th className="w-10" />
              </tr>
            </thead>
            <tbody className="divide-y divide-border/60">
              {shown.map((r) => {
                const er = errors[r.key] ?? {};
                const cell = (field: keyof EditRow, props: React.ComponentProps<typeof Input> = {}) => (
                  <Input
                    value={r[field] as string}
                    onChange={(e) => edit(r.key, field, e.target.value)}
                    aria-invalid={!!er[field] || undefined}
                    title={er[field]}
                    {...props}
                    className={cn("h-9 rounded-md border-transparent bg-transparent px-2.5 shadow-none hover:border-input", props.className)}
                  />
                );
                return (
                  <tr key={r.key} className={cn("transition-colors hover:bg-surface-hover", Object.keys(er).length > 0 && "bg-destructive/10")}>
                    <td className="px-2 py-1">
                      {cell("name", { placeholder: "e.g. Aluminium sliding window", className: "min-w-72 font-medium" })}
                      {Object.values(er).length > 0 && <p className="px-2.5 pb-1 text-xs text-destructive">{Object.values(er).join(" · ")}</p>}
                    </td>
                    <td className="px-1 py-1">
                      {cell("aliases", { placeholder: "khidki, window", className: "min-w-44" })}
                      {(r.auto_aliases ?? []).length > 0 && (
                        <div
                          className="flex max-w-64 flex-wrap items-center gap-1 px-2.5 pb-1.5"
                          title="Suggested automatically so voice notes match this item"
                        >
                          <span className="text-[11px] text-muted-foreground">Also:</span>
                          {(r.auto_aliases ?? []).map((a) => (
                            <span key={a} className="inline-flex items-center gap-0.5 rounded-full bg-secondary py-0.5 pr-0.5 pl-2 text-[11px] font-medium">
                              {a}
                              <button
                                type="button"
                                aria-label={`Remove ${a}`}
                                onClick={() => removeAuto(r.key, a)}
                                className="rounded-full p-0.5 text-muted-foreground transition-colors hover:bg-surface-hover hover:text-foreground"
                              >
                                <X className="size-3" />
                              </button>
                            </span>
                          ))}
                        </div>
                      )}
                    </td>
                    <td className="px-1 py-1">{cell("category", { className: "w-32" })}</td>
                    <td className="px-1 py-1">
                      <NativeSelect value={r.uom} onChange={(e) => edit(r.key, "uom", e.target.value)} aria-invalid={!!er.uom || undefined} className="h-9 w-28 rounded-md bg-transparent px-2.5">
                        {!(data?.uoms ?? []).includes(r.uom) && <option value={r.uom}>{r.uom || "—"}</option>}
                        {(data?.uoms ?? []).map((u) => <option key={u} value={u}>{UOM_LABEL[u] ?? u}</option>)}
                      </NativeSelect>
                    </td>
                    <td className="px-1 py-1">{cell("rate", { inputMode: "decimal", className: "w-28 text-right tabular-nums" })}</td>
                    <td className="px-1 py-1">{cell("hsn_sac", { className: "w-24 tabular-nums" })}</td>
                    <td className="px-1 py-1">{cell("gst_rate", { inputMode: "decimal", className: "w-16 text-right tabular-nums" })}</td>
                    <td className="px-1 py-1">
                      <Button variant="ghost" size="icon-sm" aria-label={`Delete ${r.name || "row"}`} onClick={() => remove(r.key)}>
                        <Trash2 className="text-muted-foreground" />
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {shown.length === 0 && <p className="p-6 text-center text-sm text-muted-foreground">No item matches “{filter}”.</p>}
        </div>
      )}
      <p className="mt-3 text-xs text-muted-foreground">
        GST % on each row is what quotes use. Check the rates with your CA. Unit: what the rate is per (sq ft, running ft, nos…).
      </p>

      <Dialog open={imported !== null} onOpenChange={(open) => !open && setImported(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Import {imported?.length ?? 0} rows</DialogTitle>
            <DialogDescription>
              <b>Merge</b> updates items with the same name and unit, and adds the new ones. <b>Replace</b> makes the CSV your
              whole rate card. Nothing is saved until you press Save.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => applyImport("replace")}>Replace all</Button>
            <Button onClick={() => applyImport("merge")}>Merge</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
