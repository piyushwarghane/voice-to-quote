"""Match extracted items to the contractor's rate card. Below the threshold we ask; we never guess."""

from dataclasses import dataclass

from rapidfuzz import fuzz

from app.models import RateItem
from app.pipeline.schemas import ExtractedItem

AMBIGUITY_GAP = 4.0  # if the top two candidates are this close, ask which one


@dataclass
class MatchResult:
    item: RateItem | None
    score: float
    question: str | None


def _candidates(r: RateItem) -> list[str]:
    names = [r.name, *r.alias_list()]
    return [n.lower() for n in names if n]


def _score(query: str, r: RateItem) -> float:
    return max(
        max(fuzz.token_set_ratio(query, c), fuzz.WRatio(query, c)) for c in _candidates(r)
    )


def match_item(item: ExtractedItem, rate_card: list[RateItem], threshold: float) -> MatchResult:
    if not rate_card:
        return MatchResult(None, 0.0, f"'{item.description}' aapke rate card mein nahi hai. Rate kya lagayein?")

    queries = [item.description.lower()]
    if item.material:
        queries.append(f"{item.material} {item.description}".lower())

    scored = sorted(
        ((max(_score(q, r) for q in queries), r) for r in rate_card),
        key=lambda t: t[0],
        reverse=True,
    )
    best_score, best = scored[0]

    if best_score < threshold:
        return MatchResult(
            None, best_score, f"'{item.description}' aapke rate card mein nahi mila. Iska rate (per unit) kya hai?"
        )

    if len(scored) > 1:
        second_score, second = scored[1]
        if second_score >= threshold and best_score - second_score < AMBIGUITY_GAP and second.name != best.name:
            return MatchResult(
                None,
                best_score,
                f"'{item.description}' — '{best.name}' (₹{best.rate}/{best.uom}) ya "
                f"'{second.name}' (₹{second.rate}/{second.uom})?",
            )

    return MatchResult(best, best_score, None)
