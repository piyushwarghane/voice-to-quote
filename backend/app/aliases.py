"""Hinglish / Marathi aliases for rate-card items, so a voice note saying "kapat" or "otta" finds the right row.

Two sources, kept apart on `RateItem`:
- `auto_aliases`: suggested by the LLM in a background job (`fill`) whenever rows are added or renamed
  (WhatsApp "rate card banao", dashboard, CSV, admin import). Added silently; removable on the dashboard.
- `aliases`: the contractor's own (CSV column, dashboard) plus words learned from their answers (`learn`):
  when a "not found" item is answered with an item from the card, the spoken word becomes that item's alias.

Aliases only decide WHICH row an item matches; the price always comes from that row. A name shared by two rows
makes the matcher ask (pipeline/match.py), and every suggestion passes the deterministic filters in `clean`.
"""

import logging
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.jobs import RATE_ALIASES, enqueue
from app.models import Job, RateItem

log = logging.getLogger(__name__)

MAX_AUTO = 6
MAX_LEN = 40
MIN_LEN = 3
BATCH = 60  # items per LLM call
LABEL_ALIASES = 6  # aliases shown to the extraction model per item
GENERIC = {
    "kaam", "kam", "work", "works", "item", "items", "fitting", "fittings", "installation", "install", "material",
    "materials", "labour", "labor", "set", "unit", "units", "nos", "sqft", "rft", "job", "lumpsum", "supply",
    "maal", "saman", "samaan", "cheez", "service", "repair", "new", "naya", "purana",
}


def normalize(word: str) -> str:
    """Lower-case Latin text, single spaces, no surrounding punctuation. Devanagari is kept as is."""
    w = re.sub(r"\s+", " ", (word or "").strip().strip(".,;:!?'\"()[]-_/")).lower()
    return w.replace("|", " ").strip()


def acceptable(word: str, own: RateItem, rows: list[RateItem]) -> bool:
    """A cleaned alias may be added to `own`: sensible length, not generic, not any row's name, not already one of
    `own`'s names, and not the contractor's own alias for a different row (theirs wins)."""
    if not (MIN_LEN <= len(word) <= MAX_LEN) or word in GENERIC or not re.search(r"\w", word):
        return False
    if any(normalize(r.name) == word for r in rows):
        return False
    if word in {normalize(a) for a in own.match_names()}:
        return False
    return not any(r is not own and word in {normalize(a) for a in r.alias_list()} for r in rows)


def clean(suggested: list[str], own: RateItem, rows: list[RateItem]) -> list[str]:
    out: list[str] = []
    for raw in suggested:
        w = normalize(raw)
        if w not in out and acceptable(w, own, rows):
            out.append(w)
        if len(out) >= MAX_AUTO:
            break
    return out


def card_label(r: RateItem) -> str:
    """How an item is listed for the extraction model: the exact name, then the other names people use."""
    extra = [*r.alias_list(), *r.auto_alias_list()][:LABEL_ALIASES]
    return f"{r.name} — also called: {', '.join(extra)}" if extra else r.name


def request_fill(db: Session, contractor_id: int) -> None:
    """Queue alias generation for the contractor's rows that have none yet (in the caller's transaction).
    One queued job per contractor is enough: it handles every row still missing aliases when it runs."""
    key = f"aliases:{contractor_id}"
    pending = db.scalar(select(Job.id).where(Job.kind == RATE_ALIASES, Job.key == key, Job.status == "queued").limit(1))
    if pending is None:
        enqueue(db, RATE_ALIASES, {"contractor_id": contractor_id}, key=key, max_attempts=4)


async def fill(llm, db: Session, contractor_id: int) -> int:
    """Generate auto aliases for every row of the contractor with `auto_aliases` NULL. Returns rows filled.
    Raises on an LLM error so the job queue retries; rows renamed meanwhile are left for the next run."""
    rows = list(db.scalars(select(RateItem).where(RateItem.contractor_id == contractor_id).order_by(RateItem.id)))
    todo = [r for r in rows if r.auto_aliases is None]
    filled = 0
    for start in range(0, len(todo), BATCH):
        batch = todo[start:start + BATCH]
        names = {r.id: r.name for r in batch}
        result = await llm.suggest_aliases(
            [{"id": r.id, "name": r.name, "uom": r.uom, "category": r.category} for r in batch])
        got = {s.id: s.aliases for s in result.items}
        for r in batch:
            db.refresh(r)
            if r.auto_aliases is not None or r.name != names[r.id]:
                continue  # edited while the LLM ran
            r.auto_aliases = "|".join(clean(got.get(r.id, []), r, rows))
            filled += 1
        db.commit()
    if filled:
        log.info("aliases filled contractor=%s rows=%s", contractor_id, filled)
    return filled


def learn(db: Session, rows: list[RateItem], old_lines: list[dict] | None, items: list, new_lines: list[dict],
          threshold: float) -> list[tuple[str, RateItem]]:
    """After a correction: an item that was NOT FOUND on the card (not an ambiguity) and is now matched to a card
    row, with no spoken price, teaches that row the word first used for it. Returns (word, row) pairs learned.
    The caller commits."""
    if not old_lines:
        return []
    by_id = {r.id: r for r in rows}
    learned: list[tuple[str, RateItem]] = []
    for item, line in zip(items, new_lines):
        row = by_id.get(line.get("rate_item_id"))
        if row is None or item.rate_override is not None:
            continue
        before = next((o for o in old_lines if o.get("source_text") == line.get("source_text")
                       and o.get("rate_item_id") is None and (o.get("match_score") or 0) < threshold), None)
        if before is None:
            continue
        word = normalize(before.get("description") or "")
        if not acceptable(word, row, rows) and word not in {normalize(a) for a in row.auto_alias_list()}:
            continue
        if word in {normalize(a) for a in row.alias_list()}:
            continue
        row.aliases = "|".join([*row.alias_list(), word])
        # The contractor's word now points at this row only: drop it from other rows' suggestions.
        for other in rows:
            if other is not row and word in {normalize(a) for a in other.auto_alias_list()}:
                other.auto_aliases = "|".join(a for a in other.auto_alias_list() if normalize(a) != word)
        learned.append((word, row))
    return learned
