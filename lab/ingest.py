"""Pull TFT matches for a fixed list of Riot IDs into SQLite.

Usage: RIOT_API_KEY=... python -m lab.ingest [--db lab.db] [--players players.toml] [--days 3]
Exit code 2 means the key is invalid or expired; in that case nothing is written.
"""
import argparse
import json
import logging
import os
import sqlite3
import sys
import time
import tomllib
from urllib.parse import quote

from lab import lines, carry as carry_mod, db, riot, riot_id

MATCH_COUNT = 30


def load_players(path: str) -> list[tuple[str, str, str]]:
    with open(path, "rb") as f:
        data = tomllib.load(f)
    return [(p["game_name"].strip(), p["tag_line"].strip(), p["platform"].strip()) for p in data.get("player", [])]


def riot_id_of(p: dict) -> str:
    return f"{p.get('riotIdGameName', '')}#{p.get('riotIdTagline', '')}"


def extract_participant(match: dict, puuid: str) -> dict | None:
    info = match.get("info", {})
    for p in info.get("participants", []):
        if p.get("puuid") != puuid:
            continue
        return {
            "match_id": match["metadata"]["match_id"],
            "game_datetime": info.get("game_datetime"),
            "placement": p.get("placement"),
            "level": p.get("level"),
            "gold_left": p.get("gold_left"),
            "last_round": p.get("last_round"),
            "players_eliminated": p.get("players_eliminated"),
            "total_damage_to_players": p.get("total_damage_to_players"),
            "time_eliminated": p.get("time_eliminated"),
            "traits": [t["name"] for t in p.get("traits", []) if t.get("tier_current", 0) > 0],
            "units": [{"name": u.get("character_id"), "star": u.get("tier"),
                       "items": u.get("itemNames", [])} for u in p.get("units", [])],
        }
    return None


def match_ids(base: str, puuid: str, since_ts: int, api_key: str, page: int = MATCH_COUNT) -> list[str]:
    """All match IDs since since_ts, newest first, asking page by page until Riot returns a short page."""
    out: list[str] = []
    while True:
        batch = riot.get(f"{base}/tft/match/v1/matches/by-puuid/{puuid}/ids?startTime={since_ts}"
                         f"&start={len(out)}&count={page}", api_key) or []
        out += batch
        if len(batch) < page:
            return out


def ingest(conn: sqlite3.Connection, riot_ids: list[tuple[str, str, str]], since_ts: int, api_key: str,
           units_table: dict | None = None, traits_table: dict | None = None) -> int:
    """Fetch new matches of the followed players and store all 8 boards of each. Returns rows added. Raises riot.KeyInvalid before any commit."""
    units_table = units_table or {}
    rows, metas = [], []
    known = {r[0] for r in conn.execute("SELECT match_id FROM match_meta")}
    for game_name, tag_line, platform in riot_ids:
        base = f"https://{riot.route(platform)}.api.riotgames.com"
        key_id = riot_id.norm(f"{game_name}#{tag_line}")
        cached = conn.execute("SELECT puuid FROM puuids WHERE riot_id = ?", (key_id,)).fetchone()
        ids = None
        if cached:
            try:
                ids = match_ids(base, cached[0], since_ts, api_key)
            except riot.PuuidUndecryptable:
                logging.info("A cached PUUID belongs to another Riot key; resolving it again")
        if ids is None:
            acct = riot.get(f"{base}/riot/account/v1/accounts/by-riot-id/{quote(game_name)}/{quote(tag_line)}", api_key)
            if not acct:
                logging.warning("A Riot ID in the players file was not found")
                continue
            with conn:
                conn.execute("INSERT OR REPLACE INTO puuids VALUES (?, ?)", (key_id, acct["puuid"]))
            ids = match_ids(base, acct["puuid"], since_ts, api_key)
        for mid in ids:
            if mid in known:
                continue
            match = riot.get(f"{base}/tft/match/v1/matches/{mid}", api_key)
            if not match:
                continue
            known.add(mid)
            info = match.get("info", {})
            for p in info.get("participants", []):
                rid = riot_id_of(p)
                row = extract_participant(match, p["puuid"])
                c, t = carry_mod.pick(row["units"], units_table, traits_table)
                rows.append((row["match_id"], p["puuid"], rid, platform, row["game_datetime"], row["placement"],
                             row["level"], row["gold_left"], json.dumps(row["traits"]), json.dumps(row["units"]), c, t,
                             row["last_round"], row["players_eliminated"], row["total_damage_to_players"],
                             row["time_eliminated"]))
            metas.append((mid, info.get("game_datetime"), info.get("tft_set_number"), 0, info.get("game_version"),
                          info.get("queueId", info.get("queue_id")), info.get("tft_game_type"), info.get("game_length")))
    with conn:
        cur = conn.executemany("INSERT OR IGNORE INTO matches (match_id, puuid, riot_id, platform, game_datetime, placement, level,"
                               " gold_left, traits_json, units_json, carry, tank, last_round, players_eliminated,"
                               " total_damage_to_players, time_eliminated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.executemany("INSERT OR IGNORE INTO match_meta (match_id, game_datetime, set_number, tier1_count,"
                         " game_version, queue_id, game_type, game_length) VALUES (?,?,?,?,?,?,?,?)", metas)
    return cur.rowcount if rows else 0


def backfill_carry(conn: sqlite3.Connection, units_table: dict, traits_table: dict | None = None) -> int:
    """Recompute carry/tank on every stored board and update the ones that changed
    (missing values, or the carry rules changed since). Returns rows updated."""
    rows = conn.execute("SELECT match_id, puuid, units_json, carry, tank FROM matches").fetchall()
    updates = []
    for m, p, u, old_carry, old_tank in rows:
        new = carry_mod.pick(json.loads(u), units_table, traits_table)
        if new != (old_carry, old_tank):
            updates.append((*new, m, p))
    with conn:
        conn.executemany("UPDATE matches SET carry = ?, tank = ? WHERE match_id = ? AND puuid = ?", updates)
    return len(updates)


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="lab.db")
    ap.add_argument("--players", default="players.toml")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--units", default="units.json")
    ap.add_argument("--patches", default="patches.toml", help="patch start times; major ones set retention")
    args = ap.parse_args(argv)
    key = os.environ.get("RIOT_API_KEY")
    if not key:
        logging.error("RIOT_API_KEY not set")
        return 2
    conn = db.connect(args.db)
    since = int(time.time()) - args.days * 86400
    try:
        follow = load_players(args.players)
        logging.info("Following %s accounts", len(follow))
        added = ingest(conn, follow, since, key, units_table=carry_mod.load_units(args.units), traits_table=carry_mod.load_traits(args.units))
    except riot.KeyInvalid as e:
        logging.error("%s. Nothing written.", e)
        return 2
    units = carry_mod.load_units(args.units)
    logging.info("Carry/tank recomputed: %s boards changed",
                 backfill_carry(conn, units, carry_mod.load_traits(args.units)))
    now = int(time.time() * 1000)
    cutoff = db.retention_cutoff(lines.load_patches(args.patches, major_only=True), now)
    from lab.pages import players_from_env  # Tobsss + opted-in testers (PAGES_TESTERS secret)
    keep = {i.lower() for p in players_from_env() for i in p.riot_ids}
    removed = db.prune(conn, cutoff_ms=cutoff, keep_totals_for=keep, majors=lines.load_majors(args.patches))
    logging.info("Added %s rows, removed %s rows from before %s UTC (keeping the current and previous major patch)",
                 added, removed, time.strftime("%Y-%m-%d %H:%M", time.gmtime(cutoff / 1000)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
