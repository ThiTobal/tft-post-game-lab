import json
import sqlite3

import pytest

from lab import climbers, db, riot

NOW = 1_800_000_000          # seconds
DAY_MS = 86_400_000


def climbers_file(tmp_path, regions, generated_at="2027-01-15T08:00:00Z"):
    p = tmp_path / "climbers.json"
    p.write_text(json.dumps({"generated_at": generated_at, "window_days": 3, "regions": regions}))
    return str(p)


def entry(rid, lp=100):
    return {"riot_id": rid, "lp_gained": lp, "games": 10}


# ---------- reading the list ----------

def test_load_climbers_reads_regions_top_n_and_round_robins(tmp_path):
    path = climbers_file(tmp_path, {
        "BR1": [entry("A#BR", 300), entry("B#BR", 200), entry("C#BR", 100)],
        "NA1": [entry("X#NA", 900), entry("Y#NA", 50)],
        "KR": [entry("K#KR")],
    })
    out = climbers.load_climbers(path, regions=["BR1", "NA1"], top=2, now=NOW)
    assert out == [("A", "BR", "br1"), ("X", "NA", "na1"), ("B", "BR", "br1"), ("Y", "NA", "na1")]


def test_load_climbers_skips_followed_accounts_and_bad_ids(tmp_path):
    path = climbers_file(tmp_path, {"BR1": [entry("Tobsss#BOIS"), entry("no-tag"), entry("Na me#Tag")]})
    out = climbers.load_climbers(path, regions=["BR1"], top=25, now=NOW, exclude={"tobsss#bois"})
    assert out == [("Na me", "Tag", "br1")]


def test_load_climbers_missing_or_stale_file_gives_nothing(tmp_path):
    assert climbers.load_climbers(str(tmp_path / "nope.json"), regions=["BR1"], top=25, now=NOW) == []
    old = climbers_file(tmp_path, {"BR1": [entry("A#BR")]}, generated_at="2020-01-01T00:00:00Z")
    assert climbers.load_climbers(old, regions=["BR1"], top=25, now=NOW) == []


def test_regions_add_kr_and_euw_in_first_72h_of_a_major_patch():
    start = (NOW - 3600) * 1000
    assert climbers.regions_for(NOW * 1000, [start]) == ["BR1", "NA1", "KR", "EUW1"]
    assert climbers.regions_for(NOW * 1000, [start - 4 * DAY_MS]) == ["BR1", "NA1"]
    assert climbers.regions_for(NOW * 1000, []) == ["BR1", "NA1"]


# ---------- following ----------

def participant(puuid, name, tag, place, units=("TFT19_Jhin",)):
    return {"puuid": puuid, "riotIdGameName": name, "riotIdTagline": tag, "placement": place, "level": 8,
            "gold_left": 2, "last_round": 30, "players_eliminated": 1, "total_damage_to_players": 90,
            "time_eliminated": 2000.0, "traits": [{"name": "TFT19_Classical", "tier_current": 1}],
            "units": [{"character_id": u, "tier": 2, "itemNames": []} for u in units]}


def match(mid, queue, parts, ts=None):
    return {"metadata": {"match_id": mid},
            "info": {"game_datetime": ts or (NOW - 3600) * 1000, "queueId": queue, "tft_set_number": 19,
                     "participants": parts}}


class FakeRiot:
    """Routes riot.get URLs to canned answers and counts calls."""

    def __init__(self, accounts, ids, matches):
        self.accounts, self.ids, self.matches, self.calls = accounts, ids, matches, []

    def __call__(self, url, key):
        self.calls.append(url)
        if "/accounts/by-riot-id/" in url:
            name, tag = url.split("/by-riot-id/")[1].split("/")
            from urllib.parse import unquote
            return self.accounts.get((unquote(name), unquote(tag)))
        if "/ids?" in url:
            puuid = url.split("/by-puuid/")[1].split("/")[0]
            start = int(url.split("start=")[1].split("&")[0])
            return self.ids.get(puuid, [])[start:start + 30] if start == 0 else []
        mid = url.rsplit("/", 1)[1]
        return self.matches.get(mid)


@pytest.fixture
def conn(tmp_path):
    return db.connect(str(tmp_path / "lab.db"))


def test_follow_stores_only_the_climbers_own_ranked_board(conn, monkeypatch):
    fake = FakeRiot(
        accounts={("A", "BR"): {"puuid": "pa"}},
        ids={"pa": ["BR1_1", "BR1_2"]},
        matches={
            "BR1_1": match("BR1_1", 1100, [participant("pa", "A", "BR", 2), participant("other", "O", "X", 1)]),
            "BR1_2": match("BR1_2", 1090, [participant("pa", "A", "BR", 5)]),   # normal: skipped
        })
    monkeypatch.setattr(riot, "get", fake)
    stats = climbers.follow(conn, [("A", "BR", "br1")], since_ts=NOW - 3 * 86400, api_key="k")
    rows = conn.execute("SELECT match_id, puuid, riot_id, platform, placement, source FROM matches").fetchall()
    assert rows == [("BR1_1", "pa", "A#BR", "br1", 2, "climber")]
    assert conn.execute("SELECT COUNT(*) FROM match_meta").fetchone()[0] == 0   # never seen by the Notion sync
    assert stats["boards"] == 1 and stats["players"] == 1


def test_follow_caches_puuid_and_skips_boards_already_stored(conn, monkeypatch):
    m = match("BR1_1", 1100, [participant("pa", "A", "BR", 3)])
    fake = FakeRiot({("A", "BR"): {"puuid": "pa"}}, {"pa": ["BR1_1"]}, {"BR1_1": m})
    monkeypatch.setattr(riot, "get", fake)
    climbers.follow(conn, [("A", "BR", "br1")], NOW - 86400, "k")
    fake.calls.clear()
    stats = climbers.follow(conn, [("A", "BR", "br1")], NOW - 86400, "k")
    assert not any("/accounts/" in c for c in fake.calls)            # PUUID from cache
    assert not any(c.endswith("/BR1_1") for c in fake.calls)         # match not fetched again
    assert stats["boards"] == 0


def test_follow_fetches_a_shared_match_once_and_stores_both_climbers(conn, monkeypatch):
    m = match("NA1_9", 1100, [participant("pa", "A", "NA", 1), participant("pb", "B", "NA", 4)])
    fake = FakeRiot({("A", "NA"): {"puuid": "pa"}, ("B", "NA"): {"puuid": "pb"}},
                    {"pa": ["NA1_9"], "pb": ["NA1_9"]}, {"NA1_9": m})
    monkeypatch.setattr(riot, "get", fake)
    climbers.follow(conn, [("A", "NA", "na1"), ("B", "NA", "na1")], NOW - 86400, "k")
    assert sum(c.endswith("/NA1_9") for c in fake.calls) == 1
    assert conn.execute("SELECT COUNT(*) FROM matches WHERE source = 'climber'").fetchone()[0] == 2


def test_follow_tags_a_board_already_stored_from_tobsss_lobby(conn, monkeypatch):
    conn.execute("INSERT INTO matches (match_id, puuid, riot_id, platform, game_datetime, placement, traits_json,"
                 " units_json) VALUES ('BR1_5', 'pa', 'A#BR', 'br1', 1, 3, '[]', '[]')")
    conn.commit()
    fake = FakeRiot({("A", "BR"): {"puuid": "pa"}}, {"pa": ["BR1_5"]},
                    {"BR1_5": match("BR1_5", 1100, [participant("pa", "A", "BR", 3)])})
    monkeypatch.setattr(riot, "get", fake)
    climbers.follow(conn, [("A", "BR", "br1")], NOW - 86400, "k")
    assert conn.execute("SELECT COUNT(*), MAX(source) FROM matches").fetchone() == (1, "climber")


def test_follow_reresolves_a_puuid_from_another_key(conn, monkeypatch):
    conn.execute("INSERT INTO puuids VALUES ('a#br', 'old-puuid')")
    conn.commit()
    fake = FakeRiot({("A", "BR"): {"puuid": "pa"}}, {"pa": []}, {})
    real = fake.__call__

    def get(url, key):
        if "/by-puuid/old-puuid/" in url:
            raise riot.PuuidUndecryptable(url)
        return real(url, key)
    monkeypatch.setattr(riot, "get", get)
    climbers.follow(conn, [("A", "BR", "br1")], NOW - 86400, "k")
    assert conn.execute("SELECT puuid FROM puuids WHERE riot_id = 'a#br'").fetchone() == ("pa",)


def test_follow_skips_unknown_riot_ids(conn, monkeypatch):
    monkeypatch.setattr(riot, "get", FakeRiot({}, {}, {}))
    stats = climbers.follow(conn, [("Gone", "BR", "br1")], NOW - 86400, "k")
    assert stats["not_found"] == 1 and stats["boards"] == 0


def test_follow_stops_at_the_request_budget(conn, monkeypatch):
    accounts = {(f"P{i}", "BR"): {"puuid": f"p{i}"} for i in range(5)}
    ids = {f"p{i}": [f"BR1_{i}"] for i in range(5)}
    ms = {f"BR1_{i}": match(f"BR1_{i}", 1100, [participant(f"p{i}", f"P{i}", "BR", 4)]) for i in range(5)}
    fake = FakeRiot(accounts, ids, ms)
    monkeypatch.setattr(riot, "get", fake)
    stats = climbers.follow(conn, [(f"P{i}", "BR", "br1") for i in range(5)], NOW - 86400, "k", max_requests=7)
    assert len(fake.calls) <= 7
    assert stats["budget_hit"] is True
    assert 1 <= stats["boards"] < 5


def test_main_without_a_file_does_nothing_and_succeeds(tmp_path, monkeypatch):
    monkeypatch.setenv("RIOT_API_KEY", "k")
    rc = climbers.main(["--db", str(tmp_path / "lab.db"), "--climbers", str(tmp_path / "none.json"),
                        "--players", str(tmp_path / "p.toml"), "--patches", str(tmp_path / "x.toml")])
    assert rc == 0


def test_main_key_invalid_exits_2_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("RIOT_API_KEY", "k")
    path = climbers_file(tmp_path, {"BR1": [entry("A#BR")]},
                         generated_at=__import__("time").strftime("%Y-%m-%dT%H:%M:%SZ", __import__("time").gmtime()))
    (tmp_path / "p.toml").write_text("")

    def bad(url, key):
        raise riot.KeyInvalid("HTTP 401")
    monkeypatch.setattr(riot, "get", bad)
    rc = climbers.main(["--db", str(tmp_path / "lab.db"), "--climbers", path,
                        "--players", str(tmp_path / "p.toml"), "--patches", str(tmp_path / "x.toml")])
    assert rc == 2
    c = sqlite3.connect(str(tmp_path / "lab.db"))
    assert c.execute("SELECT COUNT(*) FROM matches").fetchone()[0] == 0


def test_budget_grows_with_the_number_of_climbers(monkeypatch, tmp_path):
    import json as _json
    import lab.climbers as c
    seen = {}
    data = {"generated_at": "2026-12-31T00:00:00Z", "window_days": 3,
            "regions": {r: [{"riot_id": f"P{i}#{r}", "lp_gained": 100 - i, "games": 10} for i in range(25)]
                        for r in ("BR1", "NA1", "EUW1", "EUN1", "KR", "JP1")}}
    (tmp_path / "climbers.json").write_text(_json.dumps(data))
    monkeypatch.setenv("RIOT_API_KEY", "x")
    def fake_follow(conn, players, since, key, units, traits, budget, source="climber"):
        seen.setdefault("budgets", []).append((len(players), budget))
        return {"players": len(players), "not_found": 0, "boards": 0, "skipped_queue": 0, "requests": 0, "budget_hit": False}
    monkeypatch.setattr(c, "follow", fake_follow)
    monkeypatch.setattr(c.time, "time", lambda: 1798675200.0)  # 2026-12-31
    args = ["--db", str(tmp_path / "lab.db"), "--climbers", str(tmp_path / "climbers.json"), "--players", str(tmp_path / "none.toml"),
            "--units", str(tmp_path / "none.json"), "--patches", str(tmp_path / "none.toml")]
    assert c.main(args + ["--regions", "BR1,NA1"]) == 0
    assert c.main(args + ["--regions", "BR1,NA1,EUW1,EUN1,KR,JP1"]) == 0
    assert seen["budgets"] == [(50, 600), (150, 1800)]
