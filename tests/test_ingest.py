import json
import pathlib
import sqlite3

import pytest

from lab import riot, db, ingest
from lab.riot import KeyInvalid, route

FIX = pathlib.Path(__file__).parent / "fixtures" / "match_pbe.json"


class FakeResp:
    def __init__(self, status, body=None, headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.text = json.dumps(body)

    def json(self):
        return self._body


def test_route_pbe():
    assert route("pbe1") == "americas"
    assert route("br1") == "americas"
    assert route("euw1") == "europe"
    assert route("kr") == "asia"


def test_extract_participant():
    match = json.loads(FIX.read_text())
    row = ingest.extract_participant(match, "puuid-me")
    assert row["match_id"] == "PBE1_1234567890"
    assert row["placement"] == 2
    assert row["level"] == 8
    assert row["gold_left"] == 3
    assert row["game_datetime"] == 1795400000000
    assert row["traits"] == ["TFT19_TrueDamage"]
    assert len(row["units"]) == 3
    assert row["units"][0] == {"name": "TFT19_Ekko", "star": 2,
                               "items": ["TFT_Item_JeweledGauntlet", "TFT_Item_SpearOfShojin"]}


def test_extract_participant_missing_puuid_returns_none():
    match = json.loads(FIX.read_text())
    assert ingest.extract_participant(match, "nobody") is None


def test_403_raises_and_db_untouched(tmp_path, monkeypatch):
    path = tmp_path / "lab.db"
    conn = db.connect(str(path))
    before = conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0]
    monkeypatch.setattr(riot.requests, "get", lambda *a, **k: FakeResp(403, {"status": "Forbidden"}))
    with pytest.raises(KeyInvalid):
        ingest.ingest(conn, [("Tobsss", "PBE", "pbe1")], since_ts=0, api_key="x")
    after = conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0]
    assert before == after == 0


def test_429_retries(monkeypatch):
    calls = iter([FakeResp(429, {}, {"Retry-After": "0"}), FakeResp(200, {"ok": True})])
    monkeypatch.setattr(riot.requests, "get", lambda *a, **k: next(calls))
    monkeypatch.setattr(riot.time, "sleep", lambda s: None)
    assert riot.get("https://americas.api.riotgames.com/x", api_key="x") == {"ok": True}


def _fake_api(match):
    def fake_get(url, headers=None, timeout=None):
        if "/accounts/by-riot-id/" in url:
            return FakeResp(200, {"puuid": "puuid-me", "gameName": "Tobsss", "tagLine": "PBE"})
        if url.split("?")[0].endswith("/ids"):
            return FakeResp(200, ["PBE1_1234567890"])
        if "/tft/match/v1/matches/PBE1_1234567890" in url:
            return FakeResp(200, match)
        return FakeResp(404, {})
    return fake_get


def test_ingest_idempotent(tmp_path, monkeypatch):
    match = json.loads(FIX.read_text())
    monkeypatch.setattr(riot.requests, "get", _fake_api(match))
    conn = db.connect(str(tmp_path / "lab.db"))
    assert ingest.ingest(conn, [("Tobsss", "PBE", "pbe1")], since_ts=0, api_key="x") == 2
    assert ingest.ingest(conn, [("Tobsss", "PBE", "pbe1")], since_ts=0, api_key="x") == 0
    row = conn.execute("SELECT riot_id, platform, placement FROM matches WHERE puuid='puuid-me'").fetchone()
    assert row == ("Tobsss#PBE", "pbe1", 2)


def test_ingest_uses_americas_for_pbe(tmp_path, monkeypatch):
    match = json.loads(FIX.read_text())
    seen = []
    fake = _fake_api(match)

    def spy(url, headers=None, timeout=None):
        seen.append(url)
        return fake(url, headers, timeout)

    monkeypatch.setattr(riot.requests, "get", spy)
    conn = db.connect(str(tmp_path / "lab.db"))
    ingest.ingest(conn, [("Tobsss", "PBE", "pbe1")], since_ts=0, api_key="x")
    assert seen and all(u.startswith("https://americas.api.riotgames.com/") for u in seen)


def test_load_players(tmp_path):
    p = tmp_path / "players.toml"
    p.write_text('[[player]]\ngame_name = "Tobsss"\ntag_line = "PBE"\nplatform = "pbe1"\n')
    assert ingest.load_players(str(p)) == [("Tobsss", "PBE", "pbe1")]


def test_rate_limiter_waits_when_window_full():
    clock = {"t": 0.0}
    slept = []

    def sleep(s):
        slept.append(s)
        clock["t"] += s

    rl = riot.RateLimiter([(2, 1.0)], now=lambda: clock["t"], sleep=sleep)
    rl.wait(); rl.wait(); rl.wait()
    assert slept and abs(sum(slept) - 1.0) < 1e-6


def test_prune_deletes_rows_before_the_cutoff(tmp_path):
    conn = db.connect(str(tmp_path / "lab.db"))
    day = 86_400_000
    now = 100 * day
    rows = [("OLD", "p", "x#y", "pbe1", now - 31 * day, 1, 8, 0, "[]", "[]", None, None),
            ("NEW", "p", "x#y", "pbe1", now - 2 * day, 1, 8, 0, "[]", "[]", None, None)]
    conn.executemany("INSERT INTO matches (match_id, puuid, riot_id, platform, game_datetime, placement, level, gold_left, traits_json, units_json, carry, tank) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    assert db.prune(conn, cutoff_ms=now - 30 * day) == 1
    assert [r[0] for r in conn.execute("SELECT match_id FROM matches")] == ["NEW"]


def test_load_players_strips_spaces(tmp_path):
    p = tmp_path / "players.toml"
    p.write_text('[[player]]\ngame_name = "Katsuta "\ntag_line = " PBE"\nplatform = "pbe1"\n')
    assert ingest.load_players(str(p)) == [("Katsuta", "PBE", "pbe1")]


def test_ingest_stores_all_participants(tmp_path, monkeypatch):
    match = json.loads(FIX.read_text())
    monkeypatch.setattr(riot.requests, "get", _fake_api(match))
    conn = db.connect(str(tmp_path / "lab.db"))
    ingest.ingest(conn, [("Tobsss", "PBE", "pbe1")], since_ts=0, api_key="x")
    ids = sorted(r[0] for r in conn.execute("SELECT riot_id FROM matches"))
    assert ids == ["Someone#PBE", "Tobsss#PBE"]


def test_prune_also_removes_match_meta(tmp_path):
    conn = db.connect(str(tmp_path / "lab.db"))
    day = 86_400_000
    conn.execute("INSERT INTO match_meta (match_id, game_datetime, set_number, tier1_count) VALUES ('OLD', ?, 19, 0)", (0,))
    conn.commit()
    db.prune(conn, cutoff_ms=10 * day)
    assert conn.execute("SELECT COUNT(*) FROM match_meta").fetchone() == (0,)


def test_ingest_stores_guessed_carry_and_tank(tmp_path, monkeypatch):
    match = json.loads(FIX.read_text())
    monkeypatch.setattr(riot.requests, "get", _fake_api(match))
    conn = db.connect(str(tmp_path / "lab.db"))
    table = {"ekko": {"name": "Ekko", "cost": 3, "role": "Carry", "bis": []},
             "yasuo": {"name": "Yasuo", "cost": 2, "role": "Tank", "bis": []}}
    ingest.ingest(conn, [("Tobsss", "PBE", "pbe1")], since_ts=0, api_key="x", units_table=table)
    assert conn.execute("SELECT carry, tank FROM matches WHERE puuid='puuid-me'").fetchone() == ("Ekko", "Yasuo")


def test_connect_migrates_old_schema(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE matches (match_id TEXT, puuid TEXT, riot_id TEXT, platform TEXT, game_datetime INTEGER,"
                " placement INTEGER, level INTEGER, gold_left INTEGER, traits_json TEXT, units_json TEXT,"
                " PRIMARY KEY (match_id, puuid))")
    old.commit(); old.close()
    conn = db.connect(str(path))
    cols = [r[1] for r in conn.execute("PRAGMA table_info(matches)")]
    assert "carry" in cols and "tank" in cols


def test_backfill_fills_missing_carry(tmp_path):
    conn = db.connect(str(tmp_path / "lab.db"))
    units = json.dumps([{"name": "DA_Ekko19", "star": 2, "items": ["DA_InfinityEdge"]}])
    conn.execute("INSERT INTO matches (match_id, puuid, riot_id, platform, game_datetime, placement, level, gold_left, traits_json, units_json, carry, tank) VALUES ('M', 'p', 'x#y', 'pbe1', 1, 1, 8, 0, '[]', ?, NULL, NULL)", (units,))
    conn.commit()
    table = {"ekko": {"name": "Ekko", "cost": 3, "role": "Carry", "bis": []}}
    assert ingest.backfill_carry(conn, table) == 1
    assert conn.execute("SELECT carry FROM matches").fetchone() == ("Ekko",)


def test_backfill_updates_stale_carry_after_rule_change(tmp_path):
    conn = db.connect(str(tmp_path / "lab.db"))
    units = json.dumps([{"name": "DA_Ekko19", "star": 2, "items": ["DA_InfinityEdge"]}])
    conn.execute("INSERT INTO matches (match_id, puuid, riot_id, platform, game_datetime, placement, level, gold_left, traits_json, units_json, carry, tank) VALUES ('M', 'p', 'x#y', 'pbe1', 1, 1, 8, 0, '[]', ?, 'OldGuess', NULL)", (units,))
    conn.commit()
    table = {"ekko": {"name": "Ekko", "cost": 3, "role": "Carry", "bis": []}}
    assert ingest.backfill_carry(conn, table) == 1
    assert conn.execute("SELECT carry FROM matches").fetchone() == ("Ekko",)
    assert ingest.backfill_carry(conn, table) == 0  # nothing left to change


def test_ingest_stores_game_version(tmp_path, monkeypatch):
    match = json.loads(FIX.read_text())
    match["info"]["game_version"] = "Linux Version 19.1.701.5583 (Nov 20 2026/18:03:12) [PUBLIC] <Releases/19.1>"
    monkeypatch.setattr(riot.requests, "get", _fake_api(match))
    conn = db.connect(str(tmp_path / "lab.db"))
    ingest.ingest(conn, [("Tobsss", "PBE", "pbe1")], since_ts=0, api_key="x")
    assert conn.execute("SELECT game_version FROM match_meta").fetchone()[0].startswith("Linux Version 19.1.701")


DAY = 86_400_000


def test_retention_keeps_everything_until_there_are_two_major_patches():
    now = 100 * DAY
    assert db.retention_cutoff([], now) == now - db.BACKSTOP_DAYS * DAY
    assert db.retention_cutoff([90 * DAY], now) == now - db.BACKSTOP_DAYS * DAY  # PBE + 19.1: keep all


def test_retention_keeps_current_and_previous_major_patch():
    now = 100 * DAY
    # 19.1 on day 60, 19.2 on day 75, 19.3 on day 90: 19.1 goes, 19.2 and 19.3 stay
    assert db.retention_cutoff([60 * DAY, 75 * DAY, 90 * DAY], now) == 75 * DAY


def test_retention_ignores_a_major_patch_listed_ahead_of_time():
    now = 100 * DAY
    assert db.retention_cutoff([60 * DAY, 75 * DAY, 120 * DAY], now) == 60 * DAY


def test_retention_backstop_when_patches_stop_being_listed():
    now = 300 * DAY
    assert db.retention_cutoff([60 * DAY, 75 * DAY], now) == now - db.BACKSTOP_DAYS * DAY


def test_ingest_caches_puuids(tmp_path, monkeypatch):
    match = json.loads(FIX.read_text())
    seen = []
    fake = _fake_api(match)
    monkeypatch.setattr(riot.requests, "get", lambda url, headers=None, timeout=None: seen.append(url) or fake(url, headers, timeout))
    conn = db.connect(str(tmp_path / "lab.db"))
    ingest.ingest(conn, [("Tobsss", "PBE", "pbe1")], since_ts=0, api_key="x")
    seen.clear()
    ingest.ingest(conn, [("Tobsss", "PBE", "pbe1")], since_ts=0, api_key="x")
    assert not any("/accounts/by-riot-id/" in u for u in seen)


def test_ingest_stores_queue_and_game_type(tmp_path, monkeypatch):
    match = json.loads(FIX.read_text())
    match["info"]["queueId"] = 1160
    match["info"]["tft_game_type"] = "pairs"
    monkeypatch.setattr(riot.requests, "get", _fake_api(match))
    conn = db.connect(str(tmp_path / "lab.db"))
    ingest.ingest(conn, [("Tobsss", "PBE", "pbe1")], since_ts=0, api_key="x")
    assert conn.execute("SELECT queue_id, game_type FROM match_meta").fetchone() == (1160, "pairs")


def test_ingest_reads_the_old_queue_field_too(tmp_path, monkeypatch):
    match = json.loads(FIX.read_text())
    match["info"]["queue_id"] = 1100
    monkeypatch.setattr(riot.requests, "get", _fake_api(match))
    conn = db.connect(str(tmp_path / "lab.db"))
    ingest.ingest(conn, [("Tobsss", "PBE", "pbe1")], since_ts=0, api_key="x")
    assert conn.execute("SELECT queue_id, game_type FROM match_meta").fetchone() == (1100, None)


def test_match_ids_page_through_long_backfills(monkeypatch):
    """A 14-day backfill can hold more games than one page of IDs: keep asking until a short page."""
    asked = []
    all_ids = [f"BR1_{n}" for n in range(45)]
    def fake_get(url, headers=None, timeout=None):
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(url).query)
        start, count = int(q.get("start", ["0"])[0]), int(q["count"][0])
        asked.append(start)
        return FakeResp(200, all_ids[start:start + count])
    monkeypatch.setattr(riot.requests, "get", fake_get)
    ids = ingest.match_ids("https://americas.api.riotgames.com", "puuid-me", since_ts=0, api_key="x", page=20)
    assert ids == all_ids
    assert asked == [0, 20, 40]


def test_cached_puuid_from_another_key_is_resolved_again(tmp_path, monkeypatch):
    """PUUIDs are encrypted per Riot application: after a key from another app, the cached one fails with
    400 'Exception decrypting'. The ingest drops it, asks account-v1 again and carries on."""
    match = json.loads(FIX.read_text())
    calls = []
    def fake_get(url, headers=None, timeout=None):
        calls.append(url.split("?")[0])
        if "/accounts/by-riot-id/" in url:
            return FakeResp(200, {"puuid": "puuid-me", "gameName": "Tobsss", "tagLine": "PBE"})
        if "/by-puuid/puuid-old/ids" in url:
            return FakeResp(400, {"status": {"message": "Bad Request - Exception decrypting puuid-old", "status_code": 400}})
        if url.split("?")[0].endswith("/ids"):
            return FakeResp(200, ["PBE1_1234567890"])
        if "/tft/match/v1/matches/PBE1_1234567890" in url:
            return FakeResp(200, match)
        return FakeResp(404, {})
    monkeypatch.setattr(riot.requests, "get", fake_get)
    conn = db.connect(str(tmp_path / "lab.db"))
    conn.execute("INSERT INTO puuids VALUES (?, ?)", ("tobsss#pbe", "puuid-old"))
    conn.commit()
    assert ingest.ingest(conn, [("Tobsss", "PBE", "pbe1")], since_ts=0, api_key="x") == 2
    assert conn.execute("SELECT puuid FROM puuids WHERE riot_id='tobsss#pbe'").fetchone() == ("puuid-me",)
    assert sum("/accounts/by-riot-id/" in c for c in calls) == 1


def _with_new_fields(match):
    match["info"]["game_length"] = 2201.7
    p = match["info"]["participants"][0]
    p.update({"last_round": 31, "players_eliminated": 2, "total_damage_to_players": 147, "time_eliminated": 2190.4})
    return match


def test_extract_participant_reads_round_damage_and_elimination():
    match = _with_new_fields(json.loads(FIX.read_text()))
    pid = match["info"]["participants"][0]["puuid"]
    row = ingest.extract_participant(match, pid)
    assert (row["last_round"], row["players_eliminated"], row["total_damage_to_players"], row["time_eliminated"]) \
        == (31, 2, 147, 2190.4)
    other = ingest.extract_participant(match, match["info"]["participants"][1]["puuid"])
    assert (other["last_round"], other["players_eliminated"], other["total_damage_to_players"],
            other["time_eliminated"]) == (None, None, None, None)


NEW_COLS = {"last_round", "players_eliminated", "total_damage_to_players", "time_eliminated",
            "comp_page_id", "comp_match"}


def test_connect_adds_new_columns_to_an_old_db(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.executescript(db.SCHEMA)
    old.execute("INSERT INTO matches (match_id, puuid, riot_id, platform, game_datetime, placement, traits_json,"
                " units_json) VALUES ('M1','p','a#b','br1',1,1,'[]','[]')")
    old.commit()
    old.close()
    conn = db.connect(path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(matches)")}
    assert NEW_COLS <= cols
    assert "game_length" in {r[1] for r in conn.execute("PRAGMA table_info(match_meta)")}
    assert conn.execute("SELECT last_round, comp_match FROM matches WHERE match_id='M1'").fetchone() == (None, None)


def test_ingest_stores_new_fields(tmp_path, monkeypatch):
    match = _with_new_fields(json.loads(FIX.read_text()))
    monkeypatch.setattr(riot.requests, "get", _fake_api(match))
    conn = db.connect(str(tmp_path / "lab.db"))
    ingest.ingest(conn, [("Tobsss", "PBE", "pbe1")], since_ts=0, api_key="x")
    pid = match["info"]["participants"][0]["puuid"]
    assert conn.execute("SELECT last_round, players_eliminated, total_damage_to_players, time_eliminated"
                        " FROM matches WHERE puuid=?", (pid,)).fetchone() == (31, 2, 147, 2190.4)
    assert conn.execute("SELECT game_length FROM match_meta").fetchone() == (2201.7,)
