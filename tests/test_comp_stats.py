"""Phase 2 (game hub plan): per comp, patch and window, how climbers and Tobsss do on it."""
import logging

import pytest

from lab import comp_stats as cs
from lab import db
from lab.catalog import Comp

H = 3_600_000
START = 1_797_400_000_000          # a major patch start (ms)
NOW = START + 10 * 24 * H          # ten days into the patch
COMPS = {"p-jhin": Comp("p-jhin", "Classical Jhin", ()), "p-zeri": Comp("p-zeri", "Zeri Vladimir", ())}


def b(group, hours, place, comp="p-jhin", match="exact", variant="main", puuid="c1"):
    return {"group": group, "ms": START + hours * H, "placement": place, "comp": comp, "match": match,
            "variant": variant, "puuid": puuid}


def row(rows, comp, window):
    return next(r for r in rows if r["comp"] == comp and r["window"] == window)


def test_windows_follow_the_patch_start():
    w = cs.windows(START, NOW)
    assert w["first 72h"] == (START, START + 72 * H)
    assert w["whole patch"] == (START, NOW)
    assert w["last 7 days"] == (NOW - 7 * 24 * H, NOW)


def test_current_major_patch_is_the_latest_started_one(tmp_path):
    p = tmp_path / "patches.toml"
    p.write_text('[[patch]]\nstart = "2026-12-02T08:00Z"\nname = "19.1"\nmajor = true\n'
                 '[[patch]]\nstart = "2026-12-16T08:00Z"\nname = "19.2"\nmajor = true\n'
                 '[[patch]]\nstart = "2026-12-18T19:25Z"\nname = "19.2b"\n'
                 '[[patch]]\nstart = "2027-01-06T08:00Z"\nname = "19.3"\nmajor = true\n')
    name, start = cs.current_major(str(p), now_ms=1_798_000_000_000)  # Dec 2026, before 19.3
    assert name == "19.2"
    assert start == 1_797_408_000_000  # 2026-12-16T08:00Z


def test_climbers_and_tobsss_are_counted_apart():
    boards = [b("climber", 5, 1, puuid="c1"), b("climber", 6, 5, puuid="c2"), b("climber", 100, 3, puuid="c1"),
              b("me", 120, 2, puuid="me"), b("me", 130, 6, puuid="me")]
    r = row(cs.compute_rows(boards, COMPS, "19.2", START, NOW), "p-jhin", "whole patch")
    assert (r["climber_games"], r["climber_players"]) == (3, 2)
    assert r["climber_avg"] == 3.0 and r["climber_top4"] == 66.7 and r["climber_win"] == 33.3
    assert (r["my_games"], r["my_avg"], r["my_top4"]) == (2, 4.0, 50.0)
    assert r["name"] == "Classical Jhin · 19.2 · whole patch"


def test_only_exact_and_likely_boards_count():
    boards = [b("climber", 5, 1), b("climber", 6, 2, match="likely"), b("climber", 7, 8, match="early death"),
              b("climber", 8, 4, comp=None, match="unmatched")]
    r = row(cs.compute_rows(boards, COMPS, "19.2", START, NOW), "p-jhin", "whole patch")
    assert r["climber_games"] == 2


def test_windows_pick_their_own_boards():
    boards = [b("climber", 10, 1), b("climber", 200, 8)]  # day 0 and day 8
    rows = cs.compute_rows(boards, COMPS, "19.2", START, NOW)
    assert row(rows, "p-jhin", "first 72h")["climber_games"] == 1
    assert row(rows, "p-jhin", "last 7 days")["climber_games"] == 1
    assert row(rows, "p-jhin", "whole patch")["climber_games"] == 2


def test_a_comp_only_climbers_play_still_gets_a_row_with_my_games_zero():
    rows = cs.compute_rows([b("climber", 5, 2, comp="p-zeri")], COMPS, "19.2", START, NOW)
    r = row(rows, "p-zeri", "whole patch")
    assert r["my_games"] == 0 and r["my_avg"] is None
    assert not any(x["comp"] == "p-jhin" for x in rows)  # nobody played Jhin: no row


def test_boards_before_the_patch_are_left_out():
    rows = cs.compute_rows([b("climber", -5, 1)], COMPS, "19.2", START, NOW)
    assert rows == []


def test_variant_shares_of_climber_games():
    boards = [b("climber", 5, 1), b("climber", 6, 2), b("climber", 7, 3, variant="high cap"),
              b("climber", 8, 4, variant="alt")]
    r = row(cs.compute_rows(boards, COMPS, "19.2", START, NOW), "p-jhin", "whole patch")
    assert r["climber_variants"] == "main 50% · alt 25% · high cap 25%"


def test_a_comp_missing_from_the_catalog_is_skipped():
    rows = cs.compute_rows([b("climber", 5, 1, comp="p-gone")], COMPS, "19.2", START, NOW)
    assert rows == []


def test_load_boards_splits_tobsss_from_climbers(tmp_path):
    conn = db.connect(str(tmp_path / "lab.db"))
    ins = ("INSERT INTO matches (match_id, puuid, riot_id, platform, game_datetime, placement, traits_json, units_json,"
           " comp_page_id, comp_match, comp_variant, source) VALUES (?,?,?,?,?,?,'[]','[]',?,?,?,?)")
    conn.execute(ins, ("BR1_1", "pm", "Tobsss#BOIS", "br1", START, 2, "p-jhin", "exact", "main", None))
    conn.execute(ins, ("BR1_1", "px", "Someone#BR1", "br1", START, 5, "p-jhin", "exact", "main", None))   # lobby mate
    conn.execute(ins, ("BR1_2", "pc", "Climber#NA1", "na1", START, 1, "p-zeri", "likely", "alt", "climber"))
    conn.commit()
    got = sorted((x["group"], x["placement"]) for x in cs.load_boards(conn, {"tobsss#bois"}))
    assert got == [("climber", 1), ("me", 2)]


class FakeNotion:
    def __init__(self, existing):
        self.existing, self.calls = existing, []

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path.endswith("/query"):
            return {"results": [{"id": pid, "properties": {"Name": {"title": [{"plain_text": n}]}}}
                                for n, pid in self.existing.items()], "has_more": False}
        return {}


def test_sync_updates_by_name_creates_new_and_zeroes_stale(monkeypatch):
    monkeypatch.setenv("NOTION_COMP_STATS_ID", "ds-stats")
    rows = cs.compute_rows([b("climber", 5, 2)], COMPS, "19.2", START, NOW)  # Jhin: whole patch + first 72h
    f = FakeNotion({"Classical Jhin · 19.2 · whole patch": "row-1", "Zeri Vladimir · 19.2 · whole patch": "row-2"})
    created, updated, zeroed, failed = cs.sync(f, rows, "19.2", "2026-12-26T10:00:00Z")
    assert (created, updated, zeroed, failed) == (1, 1, 1, 0)
    patched = {path: body for m, path, body in f.calls if m == "PATCH"}
    assert patched["/pages/row-1"]["properties"]["Climber games"] == {"number": 1}
    assert patched["/pages/row-2"]["properties"]["Climber games"] == {"number": 0}
    assert patched["/pages/row-2"]["properties"]["Climber avg"] == {"number": None}
    post = next(body for m, path, body in f.calls if m == "POST" and path == "/pages")
    assert post["parent"] == {"type": "data_source_id", "data_source_id": "ds-stats"}
    assert post["properties"]["Comp"] == {"relation": [{"id": "p-jhin"}]}
    assert post["properties"]["Window"] == {"select": {"name": "first 72h"}}
    query = next(body for m, path, body in f.calls if path.endswith("/query"))
    assert query["filter"] == {"property": "Patch", "select": {"equals": "19.2"}}


def test_sync_logs_counts_never_names_or_ids(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("NOTION_COMP_STATS_ID", "ds-stats")

    class Failing(FakeNotion):
        def call(self, method, path, body=None):
            if method == "POST" and path == "/pages":
                raise RuntimeError("boom for row-9 p-jhin")
            return super().call(method, path, body)

    rows = cs.compute_rows([b("climber", 5, 2)], COMPS, "19.2", START, NOW)
    assert cs.sync(Failing({}), rows, "19.2", "2026-12-26T10:00:00Z")[3] == 2
    assert "p-jhin" not in caplog.text and "row-9" not in caplog.text and "Classical Jhin" not in caplog.text
