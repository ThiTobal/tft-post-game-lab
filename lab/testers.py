"""Follow the alpha testers (Stage 2): store each tester's own ranked boards in lab.db, tagged source = 'tester'.

Testers come from the PAGES_TESTERS secret (see lab/pages.py), never from this public repository. Their boards get
no match_meta row, so the Notion sync never sees them; they only feed the tester's own private page. Logs print
counts only.
"""
import argparse
import logging
import os
import sys
import time

from lab import carry as carry_mod
from lab import climbers, db, pages, riot

DEFAULT_BUDGET = 150  # Riot requests per run for all testers together (their ~3-day backlog is small)


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser(description="Store the alpha testers' own ranked boards")
    ap.add_argument("--db", default="lab.db")
    ap.add_argument("--units", default="units.json")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--max-requests", type=int, default=None,
                    help="default: 150, or 30 per day of lookback on long backfills (e.g. 27 days -> 810)")
    args = ap.parse_args(argv)
    if args.max_requests is None:
        args.max_requests = max(DEFAULT_BUDGET, 30 * args.days)
    key = os.environ.get("RIOT_API_KEY")
    if not key:
        logging.error("RIOT_API_KEY not set")
        return 2
    testers = pages.players_from_env()[1:]  # the first player is Tobsss, followed by the main ingest
    if not testers:
        climbers._summary("Testers: none listed.")
        return 0
    follow = [(rid.split("#", 1)[0], rid.split("#", 1)[1], p.platform) for p in testers for rid in p.riot_ids]
    units = carry_mod.load_units(args.units) if os.path.exists(args.units) else {}
    traits = carry_mod.load_traits(args.units) if os.path.exists(args.units) else None
    conn = db.connect(args.db)
    try:
        stats = climbers.follow(conn, follow, int(time.time()) - args.days * 86400, key, units, traits,
                                args.max_requests, source="tester")
    except riot.KeyInvalid as e:
        logging.error("%s. No tester boards written.", e)
        climbers._summary(f"Testers: key invalid or expired, nothing written ({len(testers)} listed).")
        return 2
    msg = (f"Testers: {stats['players']}/{len(follow)} accounts followed, {stats['boards']} new ranked boards, "
           f"{stats['not_found']} Riot IDs not found, {stats['requests']} requests"
           + (" — budget reached, rest next run" if stats["budget_hit"] else "") + ".")
    logging.info(msg)
    climbers._summary(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
