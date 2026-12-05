"""Phase 4 pure helpers: payment schedules (milestones), reminder timing, and spotting the contractor's
"stage done" / "paisa aa gaya" messages. No database, no LLM: the contractor confirms every action.

Milestone invoices split the *quote's taxable value* per (HSN/SAC, GST rate) group, so each milestone
invoice carries the right tax rates (gst-rules rule 6). The last milestone takes the remainder, so the
milestones always add up to exactly the quote's taxable value. Each invoice's grand total is rounded on
its own (gst.compute_totals), so the sum of the milestone totals can differ from the quote total by a
rupee or two.
"""

import re
import unicodedata
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation

from rapidfuzz import fuzz

from app.pipeline.gst import IST
from app.pipeline.units import q2

HUNDRED = Decimal("100")
MAX_MILESTONES = 6
MATCH_SCORE = 85.0  # rapidfuzz partial_ratio needed to treat a message as naming a milestone
MAX_TRIGGER_WORDS = 12  # longer messages are new-quote voice notes, not "stage done" messages
DAY_START, DAY_END = time(10, 0), time(19, 0)  # reminders reach customers only in Indian daytime

# "kaam ho gaya", "carcass complete", "material aa gaya", "zala" (Marathi)
DONE_RE = re.compile(
    r"\b(ho\s*gay[aie]|hogay[aie]|ho\s*chuk[aie]|aa\s*gay[aie]|aagay[aie]|pahunch\s*gay[aie]|lag\s*gay[aie]|"
    r"complete[d]?|done|finish(ed)?|khatam|pura\s*hua|pur[ae]\s*ho|z[h]?al[ae]|jhal[ae])\b", re.I)
# "advance ka bill bhejo", "handover invoice banao"
BILL_FOR_RE = re.compile(r"\b(bill|invoice)\b(\s+(bhejo|bhej\s*do|banao|bana\s*do|banado|send|chahiye|karo))?", re.I)
# "paisa aa gaya", "patil ka payment mil gaya", "advance received", "paise aale" (Marathi)
PAID_RE = re.compile(
    r"\b(paisa|paise|paisaa|payment|pement|amount|advance|balance|rakam|cash|upi)\b.*"
    r"\b(aa\s*gay[aie]|aagay[aie]|mil\s*gay[aie]|milgay[aie]|aay[aie]|received|jama|aal[ae]|milal[ae]|mila)\b"
    r"|^\s*(\w+\s+(ka|ki|ne)\s+)?paid\b", re.I)
# "hisaab", "baaki payment", "payment status"
STATUS_RE = re.compile(
    r"^\s*((hisaa?b|baa?ki|pending|outstanding)(\s+(payment|paisa|paise|kitna|hai|batao|dikhao|list))*"
    r"|(payment|paisa|paise)\s+(status|baa?ki|pending|kitna\s+baa?ki)(\s+\w+)?)\s*[?.!]?\s*$", re.I)
_FILLER = re.compile(r"\b(ka|ki|ke|ko|ne|hai|hain|bhi|sir|ji|please|plz|ab|abhi|wala|wali|cha|chi|che|the|ho)\b", re.I)
_NAME_SKIP = {"mr", "mrs", "ms", "sir", "ji", "shri", "smt", "madam", "bhai", "seth"}


class ScheduleError(ValueError):
    pass


# ---------- schedules ----------
def default_schedule(advance_percent: Decimal | None) -> list[dict]:
    """No schedule configured: advance + balance when the contractor asks for an advance, else one payment."""
    p = Decimal(str(advance_percent)) if advance_percent else None
    if p and 0 < p < HUNDRED:
        return [
            {"name": "Advance", "percent": str(p), "aliases": ["advance", "booking", "token"]},
            {"name": "Balance", "percent": str(HUNDRED - p),
             "aliases": ["balance", "baaki", "kaam", "handover", "final", "pura kaam"]},
        ]
    return [{"name": "Full payment", "percent": "100", "aliases": ["kaam", "handover", "final", "pura kaam", "full"]}]


def parse_schedule(raw) -> list[dict]:
    """Validate a contractor's milestone list, e.g.
    [{"name": "Advance", "percent": 40}, {"name": "Material delivery", "percent": 40, "aliases": ["carcass"]}, ...]
    Percentages must be positive and add up to exactly 100."""
    if not isinstance(raw, list) or not raw:
        raise ScheduleError("milestones must be a non-empty list")
    if len(raw) > MAX_MILESTONES:
        raise ScheduleError(f"at most {MAX_MILESTONES} milestones")
    out, total = [], Decimal("0")
    for m in raw:
        if not isinstance(m, dict):
            raise ScheduleError("each milestone must be an object")
        name = str(m.get("name") or "").strip()
        if not name or len(name) > 40:
            raise ScheduleError("milestone name is required (at most 40 characters)")
        try:
            pct = Decimal(str(m.get("percent")))
        except InvalidOperation:
            raise ScheduleError(f"milestone {name!r}: percent must be a number") from None
        if not (0 < pct <= HUNDRED) or pct != pct.quantize(Decimal("0.01")):
            raise ScheduleError(f"milestone {name!r}: percent must be between 0 and 100 (2 decimals at most)")
        aliases = [str(a).strip() for a in (m.get("aliases") or []) if str(a).strip()]
        out.append({"name": name, "percent": pct_text(pct), "aliases": aliases})
        total += pct
    if total != HUNDRED:
        raise ScheduleError(f"milestone percentages add up to {total.normalize():f}, not 100")
    return out


def contractor_schedule(milestones, advance_percent) -> list[dict]:
    """The schedule a new quote gets: the contractor's own list, else the default."""
    if milestones:
        try:
            return parse_schedule(milestones)
        except ScheduleError:
            pass  # validated on save; fall back rather than break a quote over bad config
    return default_schedule(advance_percent)


def pct_text(p) -> str:
    return f"{Decimal(str(p)).normalize():f}"


def split_schedule(lines: list[dict], schedule: list[dict], quote_number: str) -> list[list[dict]]:
    """Invoice lines for each milestone: one lump-sum line per (HSN/SAC, GST rate) group of the quote."""
    groups: dict[tuple[str, Decimal], Decimal] = {}
    for ln in lines:
        if ln.get("amount") is None:
            continue
        key = (ln.get("hsn_sac") or "", Decimal(str(ln.get("gst_rate") or 0)))
        groups[key] = groups.get(key, Decimal("0")) + Decimal(str(ln["amount"]))
    allocated = {k: Decimal("0") for k in groups}
    result: list[list[dict]] = []
    for i, m in enumerate(schedule):
        pct = Decimal(str(m["percent"]))
        last = i == len(schedule) - 1
        out = []
        for (hsn, gst), total in groups.items():
            share = total - allocated[(hsn, gst)] if last else q2(total * pct / HUNDRED)
            allocated[(hsn, gst)] += share
            if share == 0:
                continue
            desc = f"{m['name']} ({pct_text(pct)}%) as per quotation {quote_number}"
            if len(groups) > 1:
                desc += f" - items @ {pct_text(gst)}% GST"
            out.append({
                "description": desc, "source_text": "", "material": None, "dims": None, "count": None,
                "rate_item_id": None, "hsn_sac": hsn, "uom": "lumpsum", "qty": "1", "rate": str(q2(share)),
                "gst_rate": str(gst), "amount": str(q2(share)), "match_score": None, "problem": None,
            })
        result.append(out)
    return result


# ---------- timing ----------
def business_hours(dt: datetime) -> datetime:
    """Move a reminder time into 10:00-19:00 IST (same day if early, next morning if late).

    Returns UTC: SQLite drops the offset when storing, so an IST value would be read back 5.5 h off.
    """
    local = dt.astimezone(IST)
    if local.time() < DAY_START:
        local = datetime.combine(local.date(), DAY_START, IST)
    elif local.time() >= DAY_END:
        local = datetime.combine(local.date() + timedelta(days=1), DAY_START, IST)
    return local.astimezone(timezone.utc)


# ---------- reading the contractor's message ----------
def is_trigger(text: str) -> bool:
    """A short "stage done" or "X ka bill bhejo" message."""
    return len(text.split()) <= MAX_TRIGGER_WORDS and bool(DONE_RE.search(text) or BILL_FOR_RE.search(text))


# "Patil ka 10000 aaya", "10k mila", "5,000 rupay aa gaye": an amount right before a "received" word
AMOUNT_PAID_RE = re.compile(
    r"\d[\d,]*(?:\.\d+)?\s*(?:k|hazaa?r|hajaa?r|thousand|lakh|lac|rs\.?|rupa?y[ea]?|rupees)?\s*"
    r"\b(aa\s*gay[aie]|aagay[aie]|mil\s*gay[aie]|milgay[aie]|aay[aie]|received|jama|aal[ae]|milal[ae]|mila)\b", re.I)


def is_paid(text: str) -> bool:
    if len(text.split()) > MAX_TRIGGER_WORDS:
        return False
    return bool(PAID_RE.search(text)) or (bool(AMOUNT_PAID_RE.search(text)) and spoken_amount(text) is not None)


def is_status(text: str) -> bool:
    return bool(STATUS_RE.match(text))


# The customer said no: "Patil ne mana kar diya", "quote reject", "kaam nahi mila", "order cancel ho gaya",
# "nako mhanala" (Marathi). Only checked with no draft open, and only acted on when a sent quote exists;
# the contractor still confirms which quote with a button.
REJECT_RE = re.compile(
    r"\b(mana|manaa|inkaa?r)\s*(kar|kr|kiya|ho)|\breject(ed|kar|kiya)?\b|\blost\b|"
    r"\b(order|kaam|kam|deal|quote|quotation|job)\s+(nahi|nahin|nai|nhi)\s+(mila|diya|hua|hoga|chahiye)\b|"
    r"\b(order|deal|quote|quotation|job)\s+(cancel|radd)\b|\bnako\s+(mhan|bol)|\b(nahi|nahin|nai|nhi)\s+bol[ae]\b",
    re.I)


# An amount in a typed payment message: "Patil ka 10000 aaya", "10,000 mila", "10k", "10 hazaar", "1.5 lakh".
AMOUNT_WORD_RE = re.compile(
    r"(?<![\w/.-])(?:rs\.?|inr|₹)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|hazaa?r|hajaa?r|thousand|lakh|lac|lakhs)?(?![\w/-])", re.I)
SCALE = {"k": 1000, "hazar": 1000, "hazaar": 1000, "hajar": 1000, "hajaar": 1000, "thousand": 1000,
         "lakh": 100000, "lac": 100000, "lakhs": 100000}
MIN_PAYMENT = Decimal("100")  # smaller numbers are counts ("2 log"), not rupees


def spoken_amount(text: str) -> Decimal | None:
    """The first rupee amount in a typed message (>= ₹100 after any k / hazaar / lakh), else None."""
    for m in AMOUNT_WORD_RE.finditer(text or ""):
        try:
            value = Decimal(m.group(1).replace(",", ""))
        except InvalidOperation:
            continue
        if m.group(2):
            value *= SCALE[m.group(2).lower()]
        if value >= MIN_PAYMENT:
            return value.quantize(Decimal("0.01"))
    return None


def is_rejection(text: str) -> bool:
    return len(text.split()) <= MAX_TRIGGER_WORDS and bool(REJECT_RE.search(text))


# Small talk with no draft open ("Hi", "namaste ji", "good morning", "ok thanks", "🙏"): reply with a hint
# instead of sending it to Claude as a new quote (a bare "Hi" used to start an empty draft).
_GREETING_WORDS = {
    "hello", "helo", "hlo", "hey", "hy", "namaste", "namaskar", "namskar", "namaskaram", "pranam", "ram", "jai",
    "good", "morning", "afternoon", "evening", "night", "gm", "gn", "there", "ji", "sir", "bhai", "bhaiya", "sahab",
    "saheb", "dada", "boss", "ok", "okay", "k", "thanks", "thank", "you", "thx", "ty", "shukriya", "dhanyavad",
    "dhanyawad", "theek", "thik", "hai", "accha", "acha", "achha", "haan", "han", "hmm", "test", "testing",
    "नमस्ते", "नमस्कार", "हाय", "हेलो", "राम", "जी", "धन्यवाद", "ठीक", "है", "अच्छा", "हां", "हाँ",
}
# A customer saying they paid, without proof: "maine 10000 bhej diye", "payment kar diya", "paise transfer kiye",
# "paid", "पैसे भेज दिए", "paise pathavle" (Marathi). Their words are never proof: we ask for a screenshot or SMS.
_MONEY = (r"(paisa|paise|paisaa|payment|pement|paymant|amount|advance|balance|rakam|rupa?y[ea]?|rupees|rs\.?|upi|gpay|"
          r"google\s*pay|phone\s*pe|phonepe|paytm|\d[\d,]*(?:\.\d+)?\s*(?:k|hazaa?r|hajaa?r|lakh|lac)?|पैसे|पैसा|पेमेंट|रुपये|रुपए)")
_SENT = (r"(bhej\s*(diy[aei]|di|dia|diye|chuk[aei]|raha|rahi|rahe)|bhej[ae]|transfer\s*(kar\s*)?(diy[aei]|di|kiy[aei]|ki|kar\s*diy[aei])|"
         r"(pay|payment|send|jama)\s*kar\s*(diy[aei]|di|dia|diye)|kar\s*diy[aei]\s*(pay|payment)|da+l\s*(diy[aei]|di|diye)|"
         r"(clear\s*)?kar\s*(diy[aei]|di|dia|diye)|sent|paid|done|pathavl[ae]|pathvl[ae]|pathavle|keli|kela|भेज\s*\S*|ट्रांसफर|कर\s*दिया|कर\s*दिए)")
CUSTOMER_PAID_RE = re.compile(rf"{_MONEY}.*?\b{_SENT}|\b{_SENT}\b.*?{_MONEY}|^\s*(paid|payment\s+done|done\s+payment)\s*[.!]*\s*$",
                              re.I)
QUESTION_RE = re.compile(r"\?|\b(kab|kitna|kitne|kitni|kaise|kahan|kaha|kya\s+karna|kidhar|kevha|kiti|when|how)\b", re.I)
MAX_CLAIM_WORDS = 25


def is_payment_claim(text: str) -> bool:
    """A customer's own words saying they paid (not a question about paying)."""
    t = (text or "").strip()
    if not t or len(t.split()) > MAX_CLAIM_WORDS or QUESTION_RE.search(t):
        return False
    return bool(CUSTOMER_PAID_RE.search(t))


_ELONGATED = re.compile(r"h+i+|he+y+|he+l+o+|hl+o+|o+k+|ok+a+y+|hm+|thanks+|ji+", re.I)
MAX_GREETING_WORDS = 6


def is_greeting(text: str) -> bool:
    """True for a short message made only of greetings, thanks or acknowledgements (or only emoji)."""
    # Keep letters, combining marks (Devanagari vowel signs) and digits; everything else separates words.
    cleaned = "".join(ch if unicodedata.category(ch)[0] in "LMN" else " " for ch in text.lower())
    words = cleaned.split()
    if len(words) > MAX_GREETING_WORDS:
        return False
    return all(w in _GREETING_WORDS or _ELONGATED.fullmatch(w) for w in words)


def _name_tokens(name: str | None) -> list[str]:
    return [t for t in re.findall(r"\w+", (name or "").lower()) if len(t) >= 3 and t not in _NAME_SKIP]


def names_customer(text: str, customer_name: str | None) -> bool:
    words = re.findall(r"\w+", text.lower())
    return any(fuzz.ratio(tok, w) >= 85 for tok in _name_tokens(customer_name) for w in words)


def _core(text: str, customer_names: list[str | None]) -> str:
    """The message minus trigger phrases, filler words and customer names: what's left names the stage."""
    t = DONE_RE.sub(" ", text.lower())
    t = BILL_FOR_RE.sub(" ", t)
    t = PAID_RE.sub(" ", t) if PAID_RE.search(t) else t
    names = {tok for n in customer_names for tok in _name_tokens(n)}
    words = [w for w in re.findall(r"\w+", _FILLER.sub(" ", t))
             if not any(fuzz.ratio(w, n) >= 85 for n in names)]
    return " ".join(words)


def milestone_score(text: str, name: str, aliases: list[str], customer_names: list[str | None] = ()) -> float:
    core = _core(text, list(customer_names))
    if len(core) < 3:
        return 0.0
    labels = [name, *aliases]
    return max((fuzz.partial_ratio(lbl.lower(), core) for lbl in labels if len(lbl) >= 3), default=0.0)


# ---------- Estimates (no GST shown) and turning one into a quotation ----------
ESTIMATE_RE = re.compile(
    r"\b(estimate|estimet|estimation|anuman|andaz[ae]?)\b"
    r"|\b(bina|binaa|without|no)\s+gst\b|\bgst\s+(nahi|nahin|mat|na|nako|hata\w*|chhod\w*|nikal\w*)\b", re.I)
WITH_GST_RE = re.compile(r"\bgst\s+(ke\s+saath|ke\s+sath|laga\w*|add\w*|jod\w*|chahiye|daal\w*)|\bwith\s+gst\b", re.I)
MAKE_QUOTATION_RE = re.compile(r"\b(quotation|quote|kotation|qoutation|kotesan)\s*(bana\w*|bhej\w*|kar\w*|chahiye)", re.I)
SHORT_WORDS = 10


def wants_estimate(text: str | None) -> bool:
    """A voice note / message asking for a plain estimate ("estimate banao", "bina GST")."""
    return bool(ESTIMATE_RE.search(text or ""))


def gst_switch(text: str | None) -> str | None:
    """A short reply to an open draft that switches it: "estimate" (no GST) or "quote" (with GST)."""
    t = text or ""
    if len(t.split()) > SHORT_WORDS or any(ch.isdigit() for ch in t):  # sizes / prices: an edit, not a switch
        return None
    if WITH_GST_RE.search(t):
        return "quote"
    if ESTIMATE_RE.search(t):
        return "estimate"
    return None


def is_make_quotation(text: str | None) -> bool:
    """"Patil ka quotation banao": a short message (a job description with items is a new quote, not this)."""
    t = text or ""
    return len(t.split()) <= SHORT_WORDS and bool(MAKE_QUOTATION_RE.search(t))
