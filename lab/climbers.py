"""Follow the ladder's top climbers: store their own ranked boards in lab.db, tagged source = 'climber'.

The climber list (climbers.json) is read from a private data repo: top players per region by LP gained on the
public Master+ ladder over the last 3 days, as Riot IDs. PUUIDs are encrypted per Riot application, so each Riot ID is
resolved here under the lab's own key (cached in the puuids table, re-resolved when a key change makes the
cached one undecryptable).

Climber boards get no match_meta row, so the Notion sync (which joins match_meta and keeps only Tobsss's
Riot ID) never sees them, and Tobsss's own ingest never mistakes their matches for his. Only the climber's
own board is stored, ranked games only. The comp matcher labels them like any other board.

Runs after Tobsss's ingest, so his games always come first. A request budget caps the run; climbers are
taken round-robin across regions so a cut keeps the top of every region.

Usage: RIOT_API_KEY=... python -m lab.climbers --db lab.db --climbers climbers.json [--top 25] [--days 3]
Exit code 2 means the key is invalid or expired; in that case no boards are written.
"""
import argparse
import datetime as dt
import json
import logging
import os
import sqlite3
import sys
import time
from urllib.parse import quote

from lab import carry as carry_mod, db, ingest, lines, riot, riot_id

RANKED_QUEUE = 1100
BASE_REGIONS = ["BR1", "NA1"]
PATCH_REGIONS = ["KR", "EUW1"]      # added during the first PATCH_HOURS of a major patch
PATCH_HOURS = 72
MAX_AGE_DAYS = 4                    # older climbers.json = the list is stale; follow nobody
DEFAULT_BUDGET = 600                # Riot requests per run (~13 min at 95 per 2 min)
BUDGET_PER_CLIMBER = 12             # more climbers get a bigger budget (150 climbers -> 1800, ~38 min)


class BudgetHit(Exception):
    pass


def regions_for(now_ms: int, major_starts: list[int]) -> list[str]:
    """BR1 + NA1 normally; also KR + EUW1 during the first 72 h of a major patch (volume over region fit)."""
    fresh = any(0 <= now_ms - s < PATCH_HOURS * 3_600_000 for s in major_starts)
    return BASE_REGIONS + PATCH_REGIONS if fresh else list(BASE_REGIONS)


def load_climbers(path: str, regions: list[str], top: int, now: float | None = None,
                  exclude: set[str] | None = None) -> list[tuple[str, str, str]]:
    """(game_name, tag_line, platform) for the top `top` of each region, interleaved by rank.
    Missing or stale file -> []. `exclude` = lowercased 'name#tag' already followed as Tobsss."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError) as e:
        logging.info("No climber list (%s); following nobody", e.__class__.__name__)
        return []
    now = time.time() if now is None else now
    gen = dt.datetime.fromisoformat(data["generated_at"].replace("Z", "+00:00")).timestamp()
    if now - gen > MAX_AGE_DAYS * 86400:
        logging.warning("climbers.json is from %s, older than %s days; following nobody", data["generated_at"],
                        MAX_AGE_DAYS)
        return []
    exclude = exclude or set()
    per_region = []
    for region in regions:
        picked = []
        for p in data.get("regions", {}).get(region, []):
            rid = p.get("riot_id", "")
            if "#" not in rid or riot_id.norm(rid) in exclude:
                continue
            name, tag = rid.rsplit("#", 1)
            if name.strip() and tag.strip():
                picked.append((name.strip(), tag.strip(), region.lower()))
            if len(picked) == top:
                break
        per_region.append(picked)
    out = []
    for rank in range(max((len(r) for r in per_region), default=0)):
        out += [r[rank] for r in per_region if rank < len(r)]
    return out


def follow(conn: sqlite3.Connection, players: list[tuple[str, str, str]], since_ts: int, api_key: str,
           units_table: dict | None = None, traits_table: dict | None = None,
           max_requests: int = DEFAULT_BUDGET, source: str = "climber") -> dict:
    """Store each player's own ranked boards since `since_ts`, tagged `source` ('climber' or 'tester').
    Raises riot.KeyInvalid before writing boards."""
    if source not in ("climber", "tester"):
        raise ValueError(source)
    stats = {"players": 0, "not_found": 0, "boards": 0, "skipped_queue": 0, "requests": 0, "budget_hit": False}

    def get(url):
        if stats["requests"] >= max_requests:
            raise BudgetHit
        stats["requests"] += 1
        return riot.get(url, api_key)

    if source == "climber":
        stored = {(m, p) for m, p in conn.execute("SELECT match_id, puuid FROM matches WHERE source = 'climber'")}
    else:  # a tester's board stored any other way (climber, Tobsss's lobby) is never fetched again
        stored = {(m, p) for m, p in conn.execute("SELECT match_id, puuid FROM matches")}
    cache: dict[str, dict | None] = {}
    rows = []
    tagged: list[tuple[str, str]] = []
    try:
        for game_name, tag_line, platform in players:
            base = f"https://{riot.route(platform)}.api.riotgames.com"
            key_id = riot_id.norm(f"{game_name}#{tag_line}")
            cached = conn.execute("SELECT puuid FROM puuids WHERE riot_id = ?", (key_id,)).fetchone()
            puuid, ids = None, None
            if cached:
                try:
                    puuid, ids = cached[0], _ids(get, base, cached[0], since_ts)
                except riot.PuuidUndecryptable:
                    logging.info("A cached PUUID belongs to another Riot key; resolving it again")
            if ids is None:
                acct = get(f"{base}/riot/account/v1/accounts/by-riot-id/{quote(game_name)}/{quote(tag_line)}")
                if not acct:
                    stats["not_found"] += 1
                    continue
                puuid = acct["puuid"]
                with conn:
                    conn.execute("INSERT OR REPLACE INTO puuids VALUES (?, ?)", (key_id, puuid))
                ids = _ids(get, base, puuid, since_ts)
            stats["players"] += 1
            for mid in ids:
                if (mid, puuid) in stored:
                    if source == "tester":
                        tagged.append((mid, puuid))
                    continue
                if mid not in cache:
                    cache[mid] = get(f"{base}/tft/match/v1/matches/{mid}")
                m = cache[mid]
                if not m:
                    continue
                info = m.get("info", {})
                if info.get("queueId", info.get("queue_id")) != RANKED_QUEUE:
                    stats["skipped_queue"] += 1
                    stored.add((mid, puuid))
                    continue
                row = ingest.extract_participant(m, puuid)
                if not row:
                    continue
                c, t = carry_mod.pick(row["units"], units_table or {}, traits_table)
                rows.append((mid, puuid, f"{game_name}#{tag_line}", platform, row["game_datetime"], row["placement"],
                             row["level"], row["gold_left"], json.dumps(row["traits"]), json.dumps(row["units"]),
                             c, t, row["last_round"], row["players_eliminated"], row["total_damage_to_players"],
                             row["time_eliminated"]))
                stored.add((mid, puuid))
    except BudgetHit:
        stats["budget_hit"] = True
        logging.warning("Request budget (%s) reached; the rest waits for the next run", max_requests)
    # A board already stored from Tobsss's own lobby is tagged, not duplicated. 'climber' wins over 'tester', so a
    # tester who is also a top climber stays in the climber baseline (pages count the board as theirs by Riot ID).
    on_conflict = ("SET source = 'climber'" if source == "climber"
                   else "SET source = COALESCE(matches.source, 'tester')")
    with conn:
        conn.executemany(
            "INSERT INTO matches (match_id, puuid, riot_id, platform, game_datetime, placement, level, gold_left,"
            " traits_json, units_json, carry, tank, last_round, players_eliminated, total_damage_to_players,"
            f" time_eliminated, source) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'{source}')"
            f" ON CONFLICT(match_id, puuid) DO UPDATE {on_conflict}", rows)
        if source == "tester":  # boards from Tobsss's lobby already stored (source NULL) become the tester's
            conn.executemany("UPDATE matches SET source = 'tester' WHERE match_id = ? AND puuid = ? AND source IS NULL",
                             tagged)
    stats["boards"] = len(rows)
    return stats


def _ids(get, base: str, puuid: str, since_ts: int) -> list[str]:
    out: list[str] = []
    while True:
        batch = get(f"{base}/tft/match/v1/matches/by-puuid/{puuid}/ids?startTime={since_ts}"
                    f"&start={len(out)}&count={ingest.MATCH_COUNT}") or []
        out += batch
        if len(batch) < ingest.MATCH_COUNT:
            return out


def _followed(players_path: str) -> set[str]:
    try:
        return {riot_id.norm(f"{n}#{t}") for n, t, _ in ingest.load_players(players_path)}
    except FileNotFoundError:
        return set()


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="lab.db")
    ap.add_argument("--climbers", default="climbers.json")
    ap.add_argument("--players", default="players.toml", help="accounts already followed (left out here)")
    ap.add_argument("--units", default="units.json")
    ap.add_argument("--patches", default="patches.toml")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--regions", default="", help="comma-separated, e.g. BR1,NA1 (default: by patch window)")
    ap.add_argument("--max-requests", type=int, default=None,
                    help="default: 600, or 12 per climber when more are followed (150 climbers -> 1800)")
    args = ap.parse_args(argv)
    key = os.environ.get("RIOT_API_KEY")
    if not key:
        logging.error("RIOT_API_KEY not set")
        return 2
    now = time.time()
    if args.regions:
        regions = [r.strip().upper() for r in args.regions.split(",") if r.strip()]
    else:
        try:
            majors = lines.load_patches(args.patches, major_only=True)
        except FileNotFoundError:
            majors = []
        regions = regions_for(int(now * 1000), majors)
    players = load_climbers(args.climbers, regions, args.top, now=now, exclude=_followed(args.players))
    if not players:
        _summary("Climbers: none followed (no fresh climbers.json).")
        return 0
    if args.max_requests is None:
        args.max_requests = max(DEFAULT_BUDGET, BUDGET_PER_CLIMBER * len(players))
    units = carry_mod.load_units(args.units) if os.path.exists(args.units) else {}
    traits = carry_mod.load_traits(args.units) if os.path.exists(args.units) else None
    conn = db.connect(args.db)
    try:
        stats = follow(conn, players, int(now) - args.days * 86400, key, units, traits, args.max_requests)
    except riot.KeyInvalid as e:
        logging.error("%s. No climber boards written.", e)
        _summary(f"Climbers: key invalid or expired, nothing written ({len(players)} climbers listed).")
        return 2
    total = conn.execute("SELECT COUNT(*) FROM matches WHERE source = 'climber'").fetchone()[0]
    msg = (f"Climbers ({', '.join(regions)}, top {args.top}): {stats['players']}/{len(players)} followed, "
           f"{stats['boards']} new ranked boards ({total} stored), {stats['not_found']} Riot IDs not found, "
           f"{stats['requests']} requests" + (" — budget reached, rest next run" if stats["budget_hit"] else "") + ".")
    logging.info(msg)
    _summary(msg)
    return 0


def _summary(line: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


if __name__ == "__main__":
    sys.exit(main())
