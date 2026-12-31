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
from lab import climbers, db, lines, pages, riot, riot_id

BACKFILL_BUDGET = 1200  # Riot requests per new tester account for its whole-set backfill

DEFAULT_BUDGET = 150  # Riot requests per run for all testers together (their ~3-day backlog is small)


def _set_start(patches_path: str) -> int:
    """Start (seconds) of the first major patch of the current set (19.1 for every 19.x)."""
    if not os.path.exists(patches_path):
        return int(time.time()) - 30 * 86400
    majors = lines.load_majors(patches_path)
    now_ms = int(time.time() * 1000)
    started = [(ms, n) for ms, n in majors if ms <= now_ms]
    if not started:
        return int(time.time()) - 30 * 86400
    prefix = started[-1][1].split(".")[0] + "."
    return min(ms for ms, n in started if n.startswith(prefix)) // 1000


def _add(total: dict, st: dict) -> None:
    for k in ("players", "boards", "not_found", "requests"):
        total[k] += st.get(k, 0)
    total["budget_hit"] = total["budget_hit"] or st.get("budget_hit", False)


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser(description="Store the alpha testers' own ranked boards")
    ap.add_argument("--db", default="lab.db")
    ap.add_argument("--units", default="units.json")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--patches", default="patches.toml")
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
    done = {r[0] for r in conn.execute("SELECT riot_id FROM tester_backfill")}
    known = [a for a in follow if riot_id.norm(f"{a[0]}#{a[1]}") in done]
    new = [a for a in follow if riot_id.norm(f"{a[0]}#{a[1]}") not in done]
    set_start = _set_start(args.patches)
    total = {"players": 0, "boards": 0, "not_found": 0, "requests": 0, "budget_hit": False}
    backfilled = 0
    try:
        if known:
            _add(total, climbers.follow(conn, known, int(time.time()) - args.days * 86400, key, units, traits,
                                        args.max_requests, source="tester"))
        for acct in new:  # a new account: one pass from the start of the set, marked done only when complete
            st = climbers.follow(conn, [acct], set_start, key, units, traits, BACKFILL_BUDGET, source="tester")
            _add(total, st)
            if st["players"] == 1 and not st["budget_hit"]:
                with conn:
                    conn.execute("INSERT OR REPLACE INTO tester_backfill VALUES (?, ?)",
                                 (riot_id.norm(f"{acct[0]}#{acct[1]}"), int(time.time() * 1000)))
                backfilled += 1
    except riot.KeyInvalid as e:
        logging.error("%s. No tester boards written.", e)
        climbers._summary(f"Testers: key invalid or expired, nothing written ({len(testers)} listed).")
        return 2
    stats = total
    msg = (f"Testers: {stats['players']}/{len(follow)} accounts followed, {stats['boards']} new ranked boards, "
           f"{stats['not_found']} Riot IDs not found, {stats['requests']} requests"
           + (f", {backfilled}/{len(new)} new accounts backfilled from the set start" if new else "")
           + (" — budget reached, rest next run" if stats["budget_hit"] else "") + ".")
    logging.info(msg)
    climbers._summary(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
