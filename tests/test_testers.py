"""Alpha testers (Stage 2): their own ranked boards are followed like climbers', tagged 'tester', never sent to Notion."""
import json

import pytest

from lab import climbers, db, pages, riot, testers
from test_climbers import NOW, FakeRiot, match, participant


@pytest.fixture
def conn(tmp_path):
    return db.connect(str(tmp_path / "lab.db"))


def rows(conn):
    return conn.execute("SELECT match_id, puuid, riot_id, source FROM matches ORDER BY match_id").fetchall()


def test_tester_boards_are_tagged_tester_and_never_reach_notion(conn, monkeypatch):
    fake = FakeRiot({("Slooper", "BR2"): {"puuid": "ps"}}, {"ps": ["BR1_1", "BR1_2"]},
                    {"BR1_1": match("BR1_1", 1100, [participant("ps", "Slooper", "BR2", 2), participant("o", "O", "X", 1)]),
                     "BR1_2": match("BR1_2", 1090, [participant("ps", "Slooper", "BR2", 4)])})  # normal: skipped
    monkeypatch.setattr(riot, "get", fake)
    stats = climbers.follow(conn, [("Slooper", "BR2", "br1")], NOW - 86400, "k", source="tester")
    assert rows(conn) == [("BR1_1", "ps", "Slooper#BR2", "tester")]
    assert conn.execute("SELECT COUNT(*) FROM match_meta").fetchone()[0] == 0
    assert stats["boards"] == 1


def test_a_board_already_stored_as_climber_stays_climber_and_is_not_fetched_again(conn, monkeypatch):
    m = match("BR1_1", 1100, [participant("ps", "Slooper", "BR2", 1)])
    fake = FakeRiot({("Slooper", "BR2"): {"puuid": "ps"}}, {"ps": ["BR1_1"]}, {"BR1_1": m})
    monkeypatch.setattr(riot, "get", fake)
    climbers.follow(conn, [("Slooper", "BR2", "br1")], NOW - 86400, "k")            # as a climber first
    fake.calls.clear()
    climbers.follow(conn, [("Slooper", "BR2", "br1")], NOW - 86400, "k", source="tester")
    assert rows(conn) == [("BR1_1", "ps", "Slooper#BR2", "climber")]
    assert not any(c.endswith("/BR1_1") for c in fake.calls)


def test_a_board_from_tobsss_lobby_gets_tagged_tester(conn, monkeypatch):
    conn.execute("INSERT INTO matches (match_id, puuid, riot_id, platform, game_datetime, placement, traits_json,"
                 " units_json) VALUES ('BR1_5', 'ps', 'Slooper#BR2', 'br1', 1, 3, '[]', '[]')")
    conn.commit()
    fake = FakeRiot({("Slooper", "BR2"): {"puuid": "ps"}}, {"ps": ["BR1_5"]},
                    {"BR1_5": match("BR1_5", 1100, [participant("ps", "Slooper", "BR2", 3)])})
    monkeypatch.setattr(riot, "get", fake)
    climbers.follow(conn, [("Slooper", "BR2", "br1")], NOW - 86400, "k", source="tester")
    assert rows(conn) == [("BR1_5", "ps", "Slooper#BR2", "tester")]


def test_main_reads_testers_from_the_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("RIOT_API_KEY", "k")
    monkeypatch.setenv("PAGES_TESTERS", json.dumps([{"slug": "slooper", "label": "Slooper", "riot_ids": ["Slooper#BR2"]}]))
    fake = FakeRiot({("Slooper", "BR2"): {"puuid": "ps"}}, {"ps": ["BR1_1"]},
                    {"BR1_1": match("BR1_1", 1100, [participant("ps", "Slooper", "BR2", 2)])})
    monkeypatch.setattr(riot, "get", fake)
    path = str(tmp_path / "lab.db")
    assert testers.main(["--db", path, "--units", "missing.json"]) == 0
    c = db.connect(path)
    assert rows(c) == [("BR1_1", "ps", "Slooper#BR2", "tester")]
    assert any("americas.api.riotgames.com" in u for u in fake.calls)        # BR1 by default


def test_main_without_testers_does_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("RIOT_API_KEY", "k")
    monkeypatch.delenv("PAGES_TESTERS", raising=False)
    assert testers.main(["--db", str(tmp_path / "lab.db")]) == 0


def test_tester_platform_is_read_and_checked(monkeypatch):
    monkeypatch.setenv("PAGES_TESTERS", json.dumps([
        {"slug": "digs", "label": "Digs", "riot_ids": ["M4 Digs#TFT"], "platform": "NA1"},
        {"slug": "bad", "label": "Bad", "riot_ids": ["X#1"], "platform": "mars"}]))
    got = {p.slug: p.platform for p in pages.players_from_env()}
    assert got == {"tobsss": "br1", "digs": "na1"}


def test_a_testers_climber_board_counts_both_as_baseline_and_as_their_own():
    slooper = pages.Player("slooper", "Slooper", ("Slooper#BR2",))
    boards = [{"climber": True, "riot_id": "Slooper#BR2", "ms": 1, "placement": 1},
              {"climber": True, "riot_id": "Other#NA1", "ms": 2, "placement": 3},
              {"climber": False, "riot_id": "Tobsss#BOIS", "ms": 3, "placement": 2}]
    got = sorted((b["group"], b["riot_id"]) for b in pages.split_for_player(boards, slooper))
    assert got == [("climber", "Other#NA1"), ("climber", "Slooper#BR2"), ("me", "Slooper#BR2")]


def test_long_backfills_get_a_bigger_budget(monkeypatch):
    seen = {}
    monkeypatch.setenv("RIOT_API_KEY", "x")
    monkeypatch.setenv("PAGES_TESTERS", '[{"slug":"slooper","label":"Slooper","riot_ids":["Slooper#BR2"]}]')
    import lab.testers as t
    def fake_follow(conn, follow, since, key, units, traits, budget, source):
        seen["budget"] = budget
        return {"players": 1, "boards": 0, "not_found": 0, "requests": 0, "budget_hit": False}
    monkeypatch.setattr(t.climbers, "follow", fake_follow)
    monkeypatch.chdir(__import__("tempfile").mkdtemp())
    from lab import db as _db
    with _db.connect("lab.db") as c:  # an account that already had its whole-set backfill
        c.execute("INSERT INTO tester_backfill VALUES ('slooper#br2', 1)")
    assert t.main(["--days", "27"]) == 0 and seen["budget"] == 810
    assert t.main(["--days", "3"]) == 0 and seen["budget"] == 150


def _patches(tmp_path):
    p = tmp_path / "patches.toml"
    p.write_text('[[patch]]\nstart = "2026-12-02T08:00Z"\nname = "19.1"\nmajor = true\n\n'
                 '[[patch]]\nstart = "2026-12-16T08:00Z"\nname = "19.2"\nmajor = true\n')
    return str(p)


def _run(monkeypatch, tmp_path, results, testers):
    import lab.testers as t
    calls = []
    def fake_follow(conn, follow, since, key, units, traits, budget, source):
        calls.append(([f"{g}#{tl}" for g, tl, _ in follow], since, budget))
        r = results.pop(0) if results else {}
        return {"players": len(follow), "boards": 0, "not_found": 0, "requests": 1, "budget_hit": False, **r}
    monkeypatch.setattr(t.climbers, "follow", fake_follow)
    monkeypatch.setenv("RIOT_API_KEY", "x")
    monkeypatch.setenv("PAGES_TESTERS", json.dumps(testers))
    db_path = str(tmp_path / "lab.db")
    assert t.main(["--db", db_path, "--patches", _patches(tmp_path), "--units", str(tmp_path / "none.json")]) == 0
    return calls, db_path


import datetime as _dt
SET_START = int(_dt.datetime(2026, 12, 2, 8, tzinfo=_dt.timezone.utc).timestamp())
ONE = [{"slug": "slooper", "label": "Slooper", "riot_ids": ["Slooper#BR2"]}]


def test_a_new_tester_is_backfilled_from_the_set_start_and_marked_done(monkeypatch, tmp_path):
    calls, db_path = _run(monkeypatch, tmp_path, [], ONE)
    assert calls == [(["Slooper#BR2"], SET_START, 1200)]
    calls, _ = _run(monkeypatch, tmp_path, [], ONE)            # next run: a normal 3-day lookback
    assert len(calls) == 1 and calls[0][1] > SET_START and calls[0][2] == 150


def test_a_backfill_cut_short_by_the_budget_is_repeated_next_run(monkeypatch, tmp_path):
    _run(monkeypatch, tmp_path, [{"budget_hit": True}], ONE)
    calls, _ = _run(monkeypatch, tmp_path, [], ONE)
    assert calls[0][1] == SET_START


def test_a_tester_not_found_is_not_marked_done(monkeypatch, tmp_path):
    _run(monkeypatch, tmp_path, [{"players": 0, "not_found": 1}], ONE)
    calls, _ = _run(monkeypatch, tmp_path, [], ONE)
    assert calls[0][1] == SET_START


def test_known_testers_keep_the_short_lookback_while_a_new_one_backfills(monkeypatch, tmp_path):
    _run(monkeypatch, tmp_path, [], ONE)
    two = ONE + [{"slug": "koala", "label": "Koala", "riot_ids": ["Koala#BR1"]}]
    calls, _ = _run(monkeypatch, tmp_path, [], two)
    assert calls[0][0] == ["Slooper#BR2"] and calls[0][1] > SET_START
    assert calls[1] == (["Koala#BR1"], SET_START, 1200)
