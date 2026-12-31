import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS puuids (riot_id TEXT PRIMARY KEY, puuid TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS matches (
    match_id TEXT NOT NULL,
    puuid TEXT NOT NULL,
    riot_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    game_datetime INTEGER NOT NULL,
    placement INTEGER NOT NULL,
    level INTEGER,
    gold_left INTEGER,
    traits_json TEXT NOT NULL,
    units_json TEXT NOT NULL,
    carry TEXT,
    tank TEXT,
    PRIMARY KEY (match_id, puuid)
);
CREATE TABLE IF NOT EXISTS match_meta (
    match_id TEXT PRIMARY KEY,
    game_datetime INTEGER NOT NULL,
    set_number INTEGER,
    tier1_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tester_backfill (
    riot_id TEXT PRIMARY KEY,    -- normalised Riot ID of a tester account whose whole-set backfill finished
    done_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS player_totals (
    riot_id TEXT NOT NULL,       -- lowercase; only Tobsss and opted-in testers
    patch TEXT NOT NULL,         -- major patch name (19.1, 19.2 ...)
    comp_page_id TEXT NOT NULL,
    games INTEGER NOT NULL,
    place_sum INTEGER NOT NULL,
    top4 INTEGER NOT NULL,
    wins INTEGER NOT NULL,
    PRIMARY KEY (riot_id, patch, comp_page_id)
);
"""


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=60)
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(matches)")}
    for col, typ in (("carry", "TEXT"), ("tank", "TEXT"),
                     # Dec 21 (game hub, Workstream A); older rows stay NULL
                     ("last_round", "INTEGER"), ("players_eliminated", "INTEGER"),
                     ("total_damage_to_players", "INTEGER"), ("time_eliminated", "REAL"),
                     ("comp_page_id", "TEXT"), ("comp_match", "TEXT"),
                     # Dec 22 (matcher v2): which signature line matched, and the comp's Game Log Comp type
                     ("comp_variant", "TEXT"), ("comp_type", "TEXT"),
                     # Dec 22 (Workstream C): 'climber' = a followed climber's own board (no match_meta row)
                     ("source", "TEXT")):
        if col not in cols:
            conn.execute(f"ALTER TABLE matches ADD COLUMN {col} {typ}")
    meta_cols = {r[1] for r in conn.execute("PRAGMA table_info(match_meta)")}
    for col in ("tier2_count", "open_count"):  # registered Tier 2 / Open players in the lobby
        if col not in meta_cols:
            conn.execute(f"ALTER TABLE match_meta ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
    if "game_version" not in meta_cols:  # Riot's build string, e.g. "Linux Version 19.1.701.5583 (Nov 20 2026/...)"
        conn.execute("ALTER TABLE match_meta ADD COLUMN game_version TEXT")
    if "queue_id" not in meta_cols:  # Riot queue (1100 ranked, 1090 normal, 1160 Double Up); NULL on older rows
        conn.execute("ALTER TABLE match_meta ADD COLUMN queue_id INTEGER")
    if "game_length" not in meta_cols:  # seconds; NULL on rows stored before Dec 21
        conn.execute("ALTER TABLE match_meta ADD COLUMN game_length REAL")
    if "game_type" not in meta_cols:  # Riot tft_game_type: "standard", "pairs" (Double Up), ...
        conn.execute("ALTER TABLE match_meta ADD COLUMN game_type TEXT")
    conn.commit()
    return conn


BACKSTOP_DAYS = 70  # never keep Riot match data longer than this, even if patches stop being listed


def retention_cutoff(major_starts: list[int], now_ms: int) -> int:
    """Oldest game time (ms) to keep: the start of the previous major patch, so the current and
    previous major patches stay (a b patch doesn't count). PBE counts as the patch before the
    first live one, so it goes when the second live major patch lands. Never more than BACKSTOP_DAYS."""
    started = sorted(t for t in major_starts if t <= now_ms)
    backstop = now_ms - BACKSTOP_DAYS * 86_400_000
    return max(started[-2], backstop) if len(started) >= 2 else backstop


COUNTED = ("exact", "likely")


def patch_name(majors: list[tuple[int, str]], ms: int):
    """Name of the major patch a game time falls in (None before the first one)."""
    name = None
    for start, n in sorted(majors):
        if start <= ms:
            name = n
    return name


def prune(conn: sqlite3.Connection, cutoff_ms: int, keep_totals_for=frozenset(), majors=()) -> int:
    """Delete Riot match data from before `cutoff_ms`. Returns rows deleted.

    For the players in `keep_totals_for` (lowercase Riot IDs: Tobsss and opted-in testers), their own counted boards
    are first added to player_totals (games, placements, top 4s, wins per major patch and comp), in the same
    transaction, so the whole-set view survives while the raw match data goes as declared."""
    cutoff = cutoff_ms
    with conn:
        if keep_totals_for and majors:
            add = {}
            for rid, ms, place, comp in conn.execute(
                    "SELECT riot_id, game_datetime, placement, comp_page_id FROM matches WHERE game_datetime < ? "
                    "AND comp_page_id IS NOT NULL AND comp_match IN (?, ?)", (cutoff, *COUNTED)):
                rid, patch = (rid or "").lower(), patch_name(majors, ms)
                if rid not in keep_totals_for or patch is None:
                    continue
                t = add.setdefault((rid, patch, comp), [0, 0, 0, 0])
                t[0] += 1; t[1] += place; t[2] += place <= 4; t[3] += place == 1
            conn.executemany(
                "INSERT INTO player_totals VALUES (?,?,?,?,?,?,?) ON CONFLICT (riot_id, patch, comp_page_id) DO UPDATE "
                "SET games = games + excluded.games, place_sum = place_sum + excluded.place_sum, "
                "top4 = top4 + excluded.top4, wins = wins + excluded.wins",
                [(*k, *v) for k, v in add.items()])
        cur = conn.execute("DELETE FROM matches WHERE game_datetime < ?", (cutoff,))
        conn.execute("DELETE FROM match_meta WHERE game_datetime < ?", (cutoff,))
    conn.execute("VACUUM")
    return cur.rowcount


def player_totals(conn: sqlite3.Connection, riot_ids) -> list[tuple]:
    """Stored totals for these lowercase Riot IDs: (riot_id, patch, comp_page_id, games, place_sum, top4, wins)."""
    ids = sorted(riot_ids)
    if not ids:
        return []
    return conn.execute(f"SELECT * FROM player_totals WHERE riot_id IN ({','.join('?' * len(ids))}) "
                        "ORDER BY riot_id, patch, comp_page_id", ids).fetchall()


def counts(conn: sqlite3.Connection) -> str:
    """Row counts for the run log (no names, no IDs)."""
    n = lambda sql: conn.execute(sql).fetchone()[0]
    return (f"lab.db: {n('SELECT COUNT(*) FROM matches')} boards "
            f"({n('''SELECT COUNT(*) FROM matches WHERE source = 'climber' ''')} from climbers), "
            f"{n('SELECT COUNT(*) FROM match_meta')} matches, {n('SELECT COUNT(*) FROM puuids')} cached accounts")


if __name__ == "__main__":
    import sys
    print(counts(connect(sys.argv[1])))
