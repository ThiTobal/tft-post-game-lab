"""Whole-set totals: a player's own boards are summed per patch and comp before the patch prune deletes them."""
from lab import db, lines

DAY = 86_400_000
MAJORS = [(10 * DAY, "19.1"), (24 * DAY, "19.2"), (45 * DAY, "19.3")]


def board(conn, mid, rid, ms, place, comp="p-jhin", match="exact", source=None):
    conn.execute("INSERT INTO matches (match_id, puuid, riot_id, platform, game_datetime, placement, level, gold_left,"
                 " traits_json, units_json, comp_page_id, comp_match, source) VALUES (?,?,?,?,?,?,8,0,'[]','[]',?,?,?)",
                 (mid, "pu-" + rid, rid, "br1", ms, place, comp, match, source))
    conn.commit()


def test_prune_rolls_up_listed_players_only(tmp_path):
    conn = db.connect(str(tmp_path / "lab.db"))
    board(conn, "M1", "Slooper#BR2", 12 * DAY, 1)
    board(conn, "M2", "Slooper#BR2", 13 * DAY, 5)
    board(conn, "M3", "Slooper#BR2", 14 * DAY, 3, comp="p-ahri", match="likely")
    board(conn, "M4", "Slooper#BR2", 15 * DAY, 2, comp=None, match="unmatched")  # not counted
    board(conn, "M5", "Climber#NA1", 12 * DAY, 1, source="climber")              # not a listed player
    board(conn, "M6", "Slooper#BR2", 30 * DAY, 4)                                # after the cutoff: kept raw
    removed = db.prune(conn, cutoff_ms=24 * DAY, keep_totals_for={"slooper#br2"}, majors=MAJORS)
    assert removed == 5
    assert db.player_totals(conn, {"slooper#br2"}) == [
        ("slooper#br2", "19.1", "p-ahri", 1, 3, 1, 0), ("slooper#br2", "19.1", "p-jhin", 2, 6, 1, 1)]
    assert [r[0] for r in conn.execute("SELECT match_id FROM matches")] == ["M6"]


def test_totals_add_up_across_prunes(tmp_path):
    conn = db.connect(str(tmp_path / "lab.db"))
    board(conn, "M1", "Slooper#BR2", 12 * DAY, 2)
    db.prune(conn, cutoff_ms=13 * DAY, keep_totals_for={"slooper#br2"}, majors=MAJORS)
    board(conn, "M2", "Slooper#BR2", 14 * DAY, 4)
    db.prune(conn, cutoff_ms=24 * DAY, keep_totals_for={"slooper#br2"}, majors=MAJORS)
    assert db.player_totals(conn, {"slooper#br2"}) == [("slooper#br2", "19.1", "p-jhin", 2, 6, 2, 0)]


def test_prune_without_players_keeps_no_totals(tmp_path):
    conn = db.connect(str(tmp_path / "lab.db"))
    board(conn, "M1", "Slooper#BR2", 12 * DAY, 2)
    assert db.prune(conn, cutoff_ms=24 * DAY) == 1
    assert db.player_totals(conn, {"slooper#br2"}) == []


def test_board_before_the_first_major_patch_has_no_patch_and_is_not_kept(tmp_path):
    conn = db.connect(str(tmp_path / "lab.db"))
    board(conn, "PBE1", "Slooper#BR2", 5 * DAY, 1)
    db.prune(conn, cutoff_ms=24 * DAY, keep_totals_for={"slooper#br2"}, majors=MAJORS)
    assert db.player_totals(conn, {"slooper#br2"}) == []


def test_patch_name_and_load_majors(tmp_path):
    assert db.patch_name(MAJORS, 30 * DAY) == "19.2" and db.patch_name(MAJORS, 5 * DAY) is None
    p = tmp_path / "patches.toml"
    p.write_text('[[patch]]\nstart = "2026-12-01T04:00Z"\n\n[[patch]]\nstart = "2026-12-02T08:00Z"\nname = "19.1"\n'
                 'major = true\n\n[[patch]]\nstart = "2026-12-18T19:25Z"\nname = "19.2b"\n')
    assert [n for _, n in lines.load_majors(str(p))] == ["19.1"]
