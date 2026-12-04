"""Match extracted items to the contractor's rate card. Below the threshold we ask; we never guess."""

from dataclasses import dataclass

from rapidfuzz import fuzz

from app.models import RateItem
from app.pipeline.schemas import ExtractedItem
from app.pipeline.words import inr

AMBIGUITY_GAP = 4.0  # if the top two candidates are this close, ask which one
MAX_CHOICES = 4  # rows listed in a "which one?" question


@dataclass
class MatchResult:
    item: RateItem | None
    score: float
    question: str | None


def _norm(s: str) -> str:
    return " ".join((s or "").lower().split())


def _candidates(r: RateItem) -> list[str]:
    names = r.match_names()
    return [n.lower() for n in names if n]


def _score(query: str, r: RateItem) -> float:
    return max(
        max(fuzz.token_set_ratio(query, c), fuzz.WRatio(query, c)) for c in _candidates(r)
    )


def match_item(item: ExtractedItem, rate_card: list[RateItem], threshold: float) -> MatchResult:
    if not rate_card:
        return MatchResult(None, 0.0, f"'{item.description}' aapke rate card mein nahi hai. Rate kya lagayein?")

    # Exactly one row's name or one of the contractor's own aliases: that row, even when short suggested
    # aliases of other rows ("loft", "tiles") tie on fuzzy scores. Suggested (auto) aliases never get this
    # priority, so a wrong suggestion can only lead to a question, never to another row's price.
    said = _norm(item.description)
    exact = [r for r in rate_card if said in {_norm(n) for n in (r.name, *r.alias_list())}]
    if len(exact) == 1:
        return MatchResult(exact[0], 100.0, None)

    queries = [item.description.lower()]
    if item.material:
        queries.append(f"{item.material} {item.description}".lower())

    # Ties on the fuzzy score are ordered by how closely the whole word matches a name ("kapat" = "kapat"
    # before "kapat" inside "varcha kapat"), so the likeliest rows lead the "which one?" question.
    scored = sorted(
        ((max(_score(q, r) for q in queries), _closeness(said, r), r) for r in rate_card),
        key=lambda t: (t[0], t[1]),
        reverse=True,
    )
    best_score, _, best = scored[0]

    if best_score < threshold:
        return MatchResult(
            None, best_score, f"'{item.description}' aapke rate card mein nahi mila. Iska rate (per unit) kya hai?"
        )

    close = [r for s, _, r in scored if s >= threshold and best_score - s < AMBIGUITY_GAP]
    names = list(dict.fromkeys(r.name for r in close))
    if len(names) > 1:
        shown = [next(r for r in close if r.name == n) for n in names[:MAX_CHOICES]]
        options = [f"'{r.name}' (₹{inr(r.rate)}/{r.uom})" for r in shown]
        return MatchResult(None, best_score, f"'{item.description}' — {', '.join(options[:-1])} ya {options[-1]}?")

    return MatchResult(best, best_score, None)


def _closeness(said: str, r: RateItem) -> float:
    return max(fuzz.ratio(said, _norm(n)) for n in r.match_names())
