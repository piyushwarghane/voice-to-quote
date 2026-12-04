"""Queue Hinglish/Marathi alias generation for rate-card rows saved before auto aliases existed.

    python -m scripts.backfill_aliases          # queue a job for every contractor with rows lacking them
    python -m scripts.backfill_aliases --dry-run

Only queues `rate_aliases` jobs (one per contractor); the app's worker runs them, so this sends nothing
and calls no LLM itself. Safe to run twice: rows that already have suggestions are skipped.
In production: docker compose -f docker-compose.prod.yml exec app python -m scripts.backfill_aliases
"""

import argparse

from sqlalchemy import func, select

from app.aliases import request_fill
from app.db import SessionLocal
from app.models import RateItem


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    with SessionLocal() as db:
        pending = db.execute(
            select(RateItem.contractor_id, func.count())
            .where(RateItem.auto_aliases.is_(None))
            .group_by(RateItem.contractor_id)
        ).all()
        for cid, n in pending:
            print(f"contractor {cid}: {n} rows without suggestions")
            if not args.dry_run:
                request_fill(db, cid)
        if not args.dry_run:
            db.commit()
        print(f"{'would queue' if args.dry_run else 'queued'} {len(pending)} job(s)")


if __name__ == "__main__":
    main()
