// Client for the FastAPI dashboard API (backend/app/dashboard_api.py), proxied at /api by next.config.ts.

export class ApiError extends Error {
  status: number;
  errors?: RowError[];
  constructor(status: number, message: string, errors?: RowError[]) {
    super(message);
    this.status = status;
    this.errors = errors;
  }
}

export type RowError = { row: number; field: string; message: string };

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { credentials: "same-origin", ...init });
  if (res.status === 401 && !path.startsWith("/api/auth/")) {
    if (typeof window !== "undefined" && window.location.pathname !== "/login") {
      window.location.replace("/login");
    }
    throw new ApiError(401, "Please log in again.");
  }
  if (!res.ok) {
    let message = `Something went wrong (${res.status}).`;
    let errors: RowError[] | undefined;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") message = body.detail;
      else if (Array.isArray(body.detail)) message = body.detail.map((d: { msg: string }) => d.msg).join("; ");
      errors = body.errors;
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, message, errors);
  }
  return res.json() as Promise<T>;
}

export const fetcher = <T,>(path: string) => request<T>(path);

export function send<T>(method: "POST" | "PUT", path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export function upload<T>(path: string, file: File): Promise<T> {
  const form = new FormData();
  form.append("file", file);
  return request<T>(path, { method: "POST", body: form });
}

// ---------- types (mirror dashboard_api.py) ----------
export type Me = { id: number; wa_phone: string; business_name: string; owner_name: string; rate_items: number; has_upi: boolean };

export type Stats = {
  quotes_total: number;
  quotes_sent: number;
  quotes_accepted: number;
  accept_rate: number | null;
  drafts_open: number;
  invoices_sent: number;
  median_minutes_to_send: number | null;
  avg_corrections: number | null;
  median_days_to_advance: number | null;
  quoted_30d: string;
  collected_30d: string;
  amount_due: string;
};

export type QuoteRow = {
  id: number;
  kind: "quote" | "invoice" | "estimate";
  number: string | null;
  status: string;
  customer_name: string | null;
  customer_phone: string | null;
  site_address: string | null;
  total: string | null;
  open_questions: number;
  created_at: string;
  sent_at: string | null;
  accepted_at: string | null;
  paid_at: string | null;
};

export type Line = {
  description: string;
  hsn_sac: string;
  qty: string | null;
  uom: string | null;
  rate: string | null;
  gst_rate: string;
  amount: string | null;
  problem: string | null;
  source_text: string | null;
};

export type MilestoneOut = {
  id: number;
  seq: number;
  name: string;
  percent: string;
  amount: string;
  status: "pending" | "invoiced" | "paid";
  paid_at: string | null;
  invoice: { id: number; number: string | null; status: string } | null;
  received: string;
  receipts: { id: number; number: string; amount: string; received_at: string }[];
};

export type QuoteDetail = QuoteRow & {
  customer_gstin: string | null;
  site_state: string;
  transcript: string;
  questions: string[];
  readbacks: number;
  lines: Line[];
  totals: {
    doc_type: "tax_invoice" | "bill_of_supply";
    inter_state: boolean;
    subtotal: string;
    cgst: string;
    sgst: string;
    igst: string;
    round_off: string;
    grand_total: string;
  };
  milestones: MilestoneOut[];
  parent: { quote_id: number; number: string; milestone: string; percent: string } | null;
  messages: { template: string | null; status: string; error: string | null; to_phone: string; created_at: string; updated_at: string }[];
  viewed_at: string | null;
  expires_at: string | null;
  expired_at: string | null;
  rejected_at: string | null;
  rejected_by: "contractor" | "customer" | null;
  reject_reason: string | null;
  can_reject: boolean;
  can_renew: boolean;
  has_pdf: boolean;
  pay_url: string | null;
};

export type Customer = {
  key: string;
  name: string | null;
  phone: string | null;
  quotes: number;
  invoices: number;
  accepted: number;
  quoted: string;
  due: string;
  last_activity: string;
  last_quote_id: number;
};

export type Payments = {
  total_due: string;
  dues: { kind: "invoice" | "milestone"; ref_id: number; who: string; label: string; amount: string; total: string; received: string; quote_id: number; since: string | null }[];
  upcoming: { milestone_id: number; quote_id: number; quote_number: string; who: string; name: string; percent: string; amount: string }[];
  recent_paid: { kind: string; who: string; label: string; amount: string; paid_at: string | null; quote_id: number; upi_ref: string | null }[];
};

export type RateRow = {
  id: number | null;
  name: string;
  aliases: string[];
  /** Hinglish/Marathi names suggested automatically; the contractor can remove them. Absent on new rows. */
  auto_aliases?: string[];
  category: string;
  uom: string;
  rate: string;
  hsn_sac: string;
  gst_rate: string;
};

export type MilestoneSetting = { name: string; percent: string; aliases: string[] };

export type Profile = {
  wa_phone: string;
  business_name: string;
  owner_name: string;
  address: string;
  gstin: string | null;
  state_code: string;
  state_name: string;
  gst_scheme: "regular" | "composition" | "unregistered";
  upi_vpa: string | null;
  language: string;
  advance_percent: string | null;
  milestones: MilestoneSetting[] | null;
  states?: { code: string; name: string }[];
};

// ---------- formatting ----------
const inrFmt = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 0, maximumFractionDigits: 2 });

/** "123456.50" -> "₹1,23,456.5" (lakh grouping). */
export function inr(amount: string | number | null | undefined): string {
  if (amount === null || amount === undefined || amount === "") return "—";
  const n = typeof amount === "number" ? amount : Number(amount);
  return Number.isFinite(n) ? `₹${inrFmt.format(n)}` : "—";
}

/** "18.00" -> "18", "12.50" -> "12.5" */
export function num(x: string | null | undefined): string {
  if (x === null || x === undefined || x === "") return "—";
  const n = Number(x);
  return Number.isFinite(n) ? new Intl.NumberFormat("en-IN", { maximumFractionDigits: 3 }).format(n) : x;
}

export function phone(p: string | null | undefined): string {
  if (!p) return "";
  return p.length === 12 && p.startsWith("91") ? `+91 ${p.slice(2, 7)} ${p.slice(7)}` : `+${p}`;
}

export function date(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" });
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("en-IN", {
    day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: "Asia/Kolkata",
  });
}

export const STATUS: Record<string, { label: string; tone: "neutral" | "info" | "good" | "warn" | "bad" }> = {
  awaiting_confirm: { label: "Draft", tone: "warn" },
  confirmed: { label: "Ready to send", tone: "neutral" },
  converted: { label: "Quotation made", tone: "good" },
  sent: { label: "Sent", tone: "info" },
  viewed: { label: "Seen", tone: "info" },
  accepted: { label: "Accepted", tone: "good" },
  paid: { label: "Paid", tone: "good" },
  cancelled: { label: "Cancelled", tone: "bad" },
  rejected: { label: "Rejected", tone: "bad" },
  expired: { label: "Expired", tone: "neutral" },
  pending: { label: "Pending", tone: "neutral" },
  invoiced: { label: "Invoiced", tone: "info" },
  delivered: { label: "Delivered", tone: "info" },
  read: { label: "Read", tone: "good" },
  failed: { label: "Failed", tone: "bad" },
};

export const TEMPLATE_LABEL: Record<string, string> = {
  quote_sent: "Quote sent",
  invoice_sent: "Invoice sent",
  quote_reminder: "Reminder",
  payment_reminder: "Payment reminder",
  quote_accepted: "Accepted (to you)",
  customer_message: "Customer message (to you)",
  send_failed: "Not delivered (to you)",
};
