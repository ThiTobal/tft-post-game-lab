from lab.catalog import Comp, Signature
from lab.comp_match import match, match_with_ties

COLLAB = "DA_Collab19"


def comp(pid, name, *sigs, ctype=None):
    """sigs: strings like "Jhin*, Vladimir*, Thresh" or ("high cap", "Jhin*, ...")."""
    out = []
    for i, sig in enumerate(sigs):
        label, text = sig if isinstance(sig, tuple) else (("main" if i == 0 else f"variant {i}"), sig)
        names = [x.strip() for x in text.split(",")]
        out.append(Signature(label, frozenset(n.rstrip("*") for n in names),
                             frozenset(n.rstrip("*") for n in names if n.endswith("*"))))
    return Comp(pid, name, tuple(out), ctype)


# Zeri Vlad: 4 keys + 5 filler = 17 weight (the plan's example)
ZERI_VLAD = comp("p-zv", "Zeri Vladimir", "Zeri*, Vladimir*, Smeech*, Rell*, Bard, Nasus, K'Sante, Galio, Swain",
                 ctype="Fast 9")
# Vayne Trickshot: 2 keys + 6 filler = 12 weight
VAYNE_TS = comp("p-vt", "Vayne Trickshot", "Vayne*, Draven*, Braum, Twisted Fate, Gnar, Olaf, Yorick, Zac",
                ("high cap", "Vayne*, Draven*, Braum, Kai'Sa, Gnar, Olaf, Yorick, Zac"), ctype="Level 8")
JHIN = comp("p-jhin", "Classical Jhin", "Jhin*, Vladimir*, Thresh, Mel, Galio", ctype="Level 8")
SONA = comp("p-sona", "Collab Sona", "Sona*", ctype="Fast 9")
CATALOG = [ZERI_VLAD, VAYNE_TS, JHIN]


def test_all_keys_and_two_filler_is_exact():  # 12 + 2 = 14/17 = 0.82
    board = ["Zeri", "Vladimir", "Smeech", "Rell", "Bard", "Nasus", "Ahri"]
    assert match(board, 9, 2, CATALOG) == ("p-zv", "exact")


def test_key_missing_can_still_be_likely():  # Vayne Trickshot without Vayne: 3 + 6 = 9/12 = 0.75
    board = ["Draven", "Braum", "Twisted Fate", "Gnar", "Olaf", "Yorick", "Zac", "Kayle"]
    assert match(board, 8, 3, CATALOG) == ("p-vt", "likely")


def test_filler_alone_is_not_enough():  # Zeri Vlad filler only: 5/17
    assert match(["Bard", "Nasus", "K'Sante", "Galio", "Swain"], 8, 4, CATALOG) == (None, "unmatched")


def test_variant_label_is_returned():
    board = ["Vayne", "Draven", "Braum", "Kai'Sa", "Gnar", "Olaf", "Yorick", "Zac"]
    r = match_with_ties(board, 8, 1, CATALOG)
    assert (r.page_id, r.label, r.variant) == ("p-vt", "exact", "high cap")


def test_main_line_is_labelled_main():
    r = match_with_ties(["Jhin", "Vladimir", "Thresh", "Mel", "Galio"], 8, 2, CATALOG)
    assert (r.page_id, r.label, r.variant) == ("p-jhin", "exact", "main")


def test_more_weight_on_board_wins_a_tie():
    small = comp("p-s", "Small Jhin", "Jhin*, Vladimir*")
    board = ["Jhin", "Vladimir", "Thresh", "Mel", "Galio"]
    assert match(board, 8, 2, CATALOG + [small]) == ("p-jhin", "exact")


def test_unbreakable_tie_is_likely_and_reported():
    a = comp("p-a", "Vayne A", "Vayne*, Rell, Pyke")
    b = comp("p-b", "Vayne B", "Vayne*, Rell, Swain")
    r = match_with_ties(["Vayne", "Rell", "Pyke", "Swain"], 8, 2, [b, a])
    assert (r.page_id, r.label, r.ties) == ("p-a", "likely", ["Vayne A", "Vayne B"])


def test_early_death_matches_on_starred_units_only():
    assert match(["Jhin", "Ahri"], 6, 8, CATALOG) == ("p-jhin", "early death")


def test_early_death_prefers_the_comp_with_more_keys_on_board():
    assert match(["Vayne", "Draven", "Jhin"], 7, 7, CATALOG) == ("p-vt", "early death")


def test_early_death_without_any_key_has_no_comp():
    assert match(["Ahri", "Leona"], 5, 8, CATALOG) == (None, "early death")


def test_level_8_seventh_is_not_early_death():
    assert match(["Jhin", "Ahri"], 8, 7, CATALOG) == (None, "unmatched")


def test_duplicate_units_count_once():  # Jhin twice + Vladimir twice: 6/9 would be likely if counted twice
    assert match(["Jhin", "Jhin", "Ahri"], 8, 4, CATALOG) == (None, "unmatched")


def test_empty_catalog_is_unmatched():
    assert match(["Jhin"], 8, 1, []) == (None, "unmatched")


def test_comp_type_comes_with_the_match():
    r = match_with_ties(["Zeri", "Vladimir", "Smeech", "Rell", "Bard", "Nasus"], 9, 2, CATALOG)
    assert r.ctype == "Fast 9"
    assert match_with_ties(["Ahri"], 8, 4, CATALOG).ctype is None


# ---------- Collab Sona rule (Tobsss, Dec 21 23:19) ----------

def test_sona_alone_never_beats_an_exact_match():  # Game 115: Ahri-type board fully matched, Sona is its cap
    board = ["Jhin", "Vladimir", "Thresh", "Mel", "Galio", "Sona"]
    assert match(board, 10, 1, CATALOG + [SONA], traits=[COLLAB]) == ("p-jhin", "exact")


def test_sona_with_collab_beats_a_likely_match():  # Game 122: Zeri 5/8 likely, Sona + Collab = Collab Sona
    board = ["Zeri", "Vladimir", "Rell", "Bard", "Nasus", "Sona", "Mel"]
    assert match(board, 10, 2, CATALOG + [SONA], traits=[COLLAB, "DA_Classical19"], item_counts={"Sona": 3}) \
        == ("p-sona", "exact")


def test_sona_without_collab_does_not_beat_a_likely_match():
    board = ["Zeri", "Vladimir", "Rell", "Bard", "Nasus", "Sona", "Mel"]
    assert match(board, 10, 2, CATALOG + [SONA], traits=[]) == ("p-zv", "likely")


def test_sona_is_collab_sona_when_nothing_else_matches():
    assert match(["Sona", "Leona", "Garen"], 9, 5, CATALOG + [SONA], item_counts={"Sona": 3}) == ("p-sona", "likely")


def test_no_sona_on_board_never_collab_sona():
    assert match(["Leona", "Garen"], 9, 5, CATALOG + [SONA], traits=[COLLAB]) == (None, "unmatched")


# ---------- Tobsss's own games against the Dec 22 accepted catalog (matcher v2) ----------
import json
import pathlib

import pytest

from lab import catalog

FIX = pathlib.Path(__file__).parent / "fixtures"
# Games where the matcher disagrees with Tobsss (labels as corrected by him on Dec 21, 23:45). Value = the matcher's pick.
DISAGREE = {
    "BR1_69": "Ahri Mel",      # Game 69: labelled Collab Sona, but Ahri Mel is 8/10 exact, and the agreed rule says
                                       #   an exact match with another comp wins (Sona = its cap). Tobsss, Dec 22: keep rule A, fine.
    "BR1_92": None,            # Game 92: busted Zeri EDM attempt, Zeri never on the board (not a matcher miss)
    "BR1_103": "Graves Yuumi",  # Game 103: busted Graves Jazz attempt (not a matcher miss)
    "BR1_115": "Collab Sona",   # Game 115: Tobsss says Ahri Mel, but Ahri Mel is 6/10 (likely) and Sona has Collab.
                                       #   Tobsss, Dec 22: keep rule A, fine.
}


def _snapshot():
    table = json.load(open("units.json", encoding="utf-8"))
    known = {u["name"] for u in table["units"].values()}
    pages = [p for p in json.loads((FIX / "comps_snapshot_2026-12-22.json").read_text())
             if p["properties"]["Catalog status"]["select"]["name"] == "accepted"]
    return catalog.comps_from_pages(pages, known)


GAMES = json.loads((FIX / "tobsss_boards.json").read_text())


@pytest.mark.parametrize("g", GAMES, ids=[f'game{g["game"]}' for g in GAMES])
def test_tobsss_named_games(g):
    comps = _snapshot()
    names = {c.page_id: c.name for c in comps}
    page, _ = match(g["units"], g["level"], g["placement"], comps, g["traits"], g["itemized"], g["items"], g["stars"])
    got = names.get(page)
    if g["match_id"] in DISAGREE:
        assert got == DISAGREE[g["match_id"]]
    else:
        assert got == g["expected"] or (got is None and g["expected"] == "Flex")


def test_game_122_is_collab_sona():
    g = next(g for g in GAMES if g["match_id"] == "BR1_122")
    comps = _snapshot()
    r = match_with_ties(g["units"], g["level"], g["placement"], comps, g["traits"], g["itemized"], g["items"], g["stars"])
    assert ({c.page_id: c.name for c in comps}[r.page_id], r.ctype) == ("Collab Sona", "Fast 9")


def test_game_98_is_ahri_mel():  # the acceptance case for the itemized tie-break
    g = next(g for g in GAMES if g["game"] == 98)
    comps = _snapshot()
    r = match_with_ties(g["units"], g["level"], g["placement"], comps, g["traits"], g["itemized"], g["items"], g["stars"])
    assert {c.page_id: c.name for c in comps}[r.page_id] == "Ahri Mel"


# ---------- relabel_all + CLI (Task 5) ----------
from lab import comp_match, db


def _db(tmp_path, units=("TFT19_Jhin", "TFT19_Vladimir", "TFT19_Thresh", "TFT19_Mel", "TFT19_Galio")):
    conn = db.connect(str(tmp_path / "lab.db"))
    conn.execute("INSERT INTO matches (match_id, puuid, riot_id, platform, game_datetime, placement, level, gold_left,"
                 " traits_json, units_json) VALUES ('BR1_1','p','Tobsss#BOIS','br1',1,2,8,0,'[]',?)",
                 (json.dumps([{"name": u, "star": 2, "items": []} for u in units]),))
    conn.commit()
    return conn


TABLE = json.load(open("units.json", encoding="utf-8"))


def test_relabel_writes_page_label_variant_and_type(tmp_path):
    conn = _db(tmp_path)
    assert comp_match.relabel_all(conn, [JHIN], TABLE) == 1
    assert conn.execute("SELECT comp_page_id, comp_match, comp_variant, comp_type FROM matches").fetchone() \
        == ("p-jhin", "exact", "main", "Level 8")
    assert comp_match.relabel_all(conn, [JHIN], TABLE) == 0  # nothing changed the second time


def test_relabel_recomputes_when_catalog_grows(tmp_path):
    conn = _db(tmp_path)
    comp_match.relabel_all(conn, [], TABLE)
    assert conn.execute("SELECT comp_page_id, comp_match FROM matches").fetchone() == (None, "unmatched")
    comp_match.relabel_all(conn, [JHIN], TABLE)
    assert conn.execute("SELECT comp_page_id, comp_match FROM matches").fetchone() == ("p-jhin", "exact")


def test_relabel_uses_the_boards_traits(tmp_path):
    conn = _db(tmp_path, units=("TFT19_Zeri", "TFT19_Vladimir", "TFT19_Rell", "TFT19_Bard", "TFT19_Nasus", "TFT19_Sona"))
    conn.execute("UPDATE matches SET traits_json = ?, units_json = ?", (json.dumps([COLLAB]), json.dumps(
        [{"name": u, "star": 2, "items": (["A", "B", "C"] if u == "TFT19_Sona" else [])}
         for u in ("TFT19_Zeri", "TFT19_Vladimir", "TFT19_Rell", "TFT19_Bard", "TFT19_Nasus", "TFT19_Sona")]),))
    comp_match.relabel_all(conn, [ZERI_VLAD, SONA], TABLE)
    assert conn.execute("SELECT comp_page_id, comp_match FROM matches").fetchone() == ("p-sona", "exact")


def test_relabel_reports_ties(tmp_path):
    conn = _db(tmp_path, units=("TFT19_Vayne", "TFT19_Rell", "TFT19_Pyke", "TFT19_Swain"))
    a = comp("p-a", "Vayne A", "Vayne*, Rell, Pyke")
    b = comp("p-b", "Vayne B", "Vayne*, Rell, Swain")
    ties = []
    comp_match.relabel_all(conn, [a, b], TABLE, ties=ties)
    assert ties == ["Vayne A = Vayne B"]  # comp names only: run logs are public and climber boards share this list


def test_relabel_keeps_old_labels_when_catalog_unavailable(tmp_path, monkeypatch):
    conn = _db(tmp_path)
    comp_match.relabel_all(conn, [JHIN], TABLE)
    conn.close()

    def boom(notion, known):
        raise catalog.CatalogUnavailable("HTTP 404: object_not_found Could not find database")
    monkeypatch.setattr(comp_match.catalog, "load_catalog", boom)
    monkeypatch.setenv("NOTION_TOKEN", "secret-token-value")
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert comp_match.main(["--db", str(tmp_path / "lab.db"), "--units", "units.json"]) == 0
    conn = db.connect(str(tmp_path / "lab.db"))
    assert conn.execute("SELECT comp_page_id, comp_match FROM matches").fetchone() == ("p-jhin", "exact")
    text = summary.read_text()
    assert "keeping previous labels" in text and "Could not find database" in text
    assert "secret-token-value" not in text


def test_main_without_token_is_a_noop(tmp_path, monkeypatch):
    _db(tmp_path).close()
    monkeypatch.delenv("NOTION_TOKEN", raising=False)
    assert comp_match.main(["--db", str(tmp_path / "lab.db"), "--units", "units.json"]) == 0
    conn = db.connect(str(tmp_path / "lab.db"))
    assert conn.execute("SELECT comp_match FROM matches").fetchone() == (None,)


def test_main_logs_at_most_20_tie_lines(tmp_path, monkeypatch, caplog):
    import logging
    conn = _db(tmp_path, units=("TFT19_Vayne", "TFT19_Rell", "TFT19_Pyke", "TFT19_Swain"))
    for n in range(30):
        conn.execute("INSERT INTO matches (match_id, puuid, riot_id, platform, game_datetime, placement, level,"
                     " gold_left, traits_json, units_json) SELECT match_id || ?, puuid, riot_id, platform,"
                     " game_datetime, placement, level, gold_left, traits_json, units_json FROM matches"
                     " WHERE match_id = 'BR1_1'", (f"_{n}",))
    conn.commit()
    conn.close()
    a = comp("p-a", "Vayne A", "Vayne*, Rell, Pyke")
    b = comp("p-b", "Vayne B", "Vayne*, Rell, Swain")
    monkeypatch.setattr(comp_match.catalog, "load_catalog", lambda notion, known: [a, b])
    monkeypatch.setenv("NOTION_TOKEN", "t")
    caplog.set_level(logging.INFO)
    comp_match.main(["--db", str(tmp_path / "lab.db"), "--units", "units.json"])
    assert caplog.text.count("tie (labelled likely)") == 20
    assert "31 boards tie" in caplog.text


def test_no_accepted_comps_yet_changes_nothing(tmp_path, monkeypatch):
    _db(tmp_path).close()
    monkeypatch.setattr(comp_match.catalog, "load_catalog", lambda notion, known: [])
    monkeypatch.setenv("NOTION_TOKEN", "t")
    assert comp_match.main(["--db", str(tmp_path / "lab.db"), "--units", "units.json"]) == 0
    conn = db.connect(str(tmp_path / "lab.db"))
    assert conn.execute("SELECT comp_page_id, comp_match FROM matches").fetchone() == (None, None)


# ---------- Dec 22 follow-up: itemized tie-break, PBE boards left out ----------

def test_itemized_units_on_the_board_break_a_tie():  # Game 98: Ahri Mel vs Ahri Classical at 6/10 each
    mel = comp("p-mel", "Ahri Mel", "Ahri*, Mel, Garen, Leona, K'Sante, Galio, Smeech, Swain")
    classical = comp("p-cl", "Ahri Classical", "Ahri*, Vladimir, Thresh, Garen, Leona, Nasus, Swain, Renata Glasc")
    board = ["Lillia", "Renata Glasc", "Ahri", "Gragas", "Garen", "Mel", "Leona", "Evelynn"]
    r = match_with_ties(board, 8, 6, [classical, mel], itemized=["Ahri", "Garen", "Mel", "Leona"])
    assert (r.page_id, r.label, r.ties) == ("p-mel", "likely", [])


def test_itemized_tie_break_never_changes_a_clear_winner():
    board = ["Jhin", "Vladimir", "Thresh", "Mel", "Galio", "Zeri", "Rell"]
    assert match(board, 8, 2, CATALOG, itemized=["Zeri", "Rell"]) == ("p-jhin", "exact")


def test_pbe_boards_are_left_unlabelled(tmp_path):
    conn = _db(tmp_path)
    conn.execute("UPDATE matches SET platform = 'pbe1', comp_page_id = 'old', comp_match = 'exact'")
    comp_match.relabel_all(conn, [JHIN], TABLE)
    assert conn.execute("SELECT comp_page_id, comp_match, comp_variant, comp_type FROM matches").fetchone() \
        == (None, None, None, None)


# ---------- Dec 24 (Tobsss): Collab Sona needs Sona on 3 items; 3-star bonus in reroll comps ----------
QIYANA = comp("p-qe", "Qiyana Evelynn reroll", "Qiyana*, Gragas*, Evelynn*, Kennen, Ekko, K'Sante", ctype="2-cost reroll")
RENEGADE = comp("p-rg", "Renegade Graves", "Graves*, Aurora*, Zac, Pyke, Taric, Yorick, Samira, Evelynn", ctype="Fast 9")


def test_bench_sona_without_items_is_not_collab_sona():  # Game 113: Sona 1-star, no items, Collab active
    board = ["Qiyana", "Gragas", "Kennen", "K'Sante", "Vladimir", "Pyke", "Sona", "Zeri"]
    r = match_with_ties(board, 10, 2, [QIYANA, ZERI_VLAD, SONA], traits=[COLLAB],
                        item_counts={"Qiyana": 3, "Gragas": 3, "Pyke": 3, "Sona": 0})
    assert r.page_id == "p-qe"


def test_sona_under_3_items_with_nothing_else_is_unmatched():
    board = ["Sona", "Leona", "Garen"]
    assert match(board, 9, 5, CATALOG + [SONA], traits=[COLLAB], item_counts={"Sona": 2}) == (None, "unmatched")


def test_sona_on_3_items_still_loses_to_an_exact_match():
    board = ["Jhin", "Vladimir", "Thresh", "Mel", "Galio", "Sona"]
    assert match(board, 10, 1, CATALOG + [SONA], traits=[COLLAB], item_counts={"Sona": 3}) == ("p-jhin", "exact")


def test_three_star_itemized_key_pulls_a_reroll_board_home():  # another player's board in Game 90's lobby
    board = ["Qiyana", "Evelynn", "K'Sante", "Aurora", "Pyke", "Leona", "Rell", "Dr. Mundo", "Graves"]
    stars = {"Qiyana": 3, "Evelynn": 2, "K'Sante": 2, "Aurora": 2, "Graves": 2}
    items = {"Qiyana": 3, "Aurora": 3, "Dr. Mundo": 3, "Graves": 2}
    assert match(board, 9, 5, [QIYANA, RENEGADE], item_counts=items) == ("p-rg", "likely")  # no stars: as before
    assert match(board, 9, 5, [QIYANA, RENEGADE], item_counts=items, stars=stars) == ("p-qe", "likely")


def test_three_star_bonus_needs_items():
    board = ["Qiyana", "Evelynn", "K'Sante", "Aurora", "Pyke", "Leona", "Rell", "Dr. Mundo", "Graves"]
    stars = {"Qiyana": 3, "Evelynn": 2}
    items = {"Aurora": 3, "Dr. Mundo": 3, "Graves": 2}
    assert match(board, 9, 5, [QIYANA, RENEGADE], item_counts=items, stars=stars) == ("p-rg", "likely")


def test_three_star_bonus_only_for_starred_units_of_reroll_comps():
    # Evelynn is filler in Renegade Graves (a Fast 9 comp): a 3-star itemized Evelynn adds nothing there
    board = ["Graves", "Aurora", "Pyke", "Evelynn", "Zac"]
    on_plain = match_with_ties(board, 9, 3, [RENEGADE], item_counts={"Graves": 3}).label
    with_star = match_with_ties(board, 9, 3, [RENEGADE], item_counts={"Graves": 3, "Evelynn": 2},
                                stars={"Evelynn": 3}).label
    assert on_plain == with_star


def test_reroll_with_a_2_star_carry_still_matches():
    board = ["Qiyana", "Gragas", "Evelynn", "Kennen", "Ekko"]
    assert match(board, 8, 3, [QIYANA, RENEGADE], item_counts={"Qiyana": 3},
                 stars={"Qiyana": 2, "Gragas": 2, "Evelynn": 2}) == ("p-qe", "exact")


def test_score_never_goes_above_1():
    board = ["Qiyana", "Gragas", "Evelynn", "Kennen", "Ekko", "K'Sante"]
    items = {"Qiyana": 3, "Gragas": 3, "Evelynn": 3}
    r = match_with_ties(board, 8, 1, [QIYANA], item_counts=items, stars={"Qiyana": 3, "Gragas": 3, "Evelynn": 3})
    assert (r.page_id, r.label) == ("p-qe", "exact")
