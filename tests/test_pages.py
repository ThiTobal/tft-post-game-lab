"""Player pages (Stage 2): one private static page per player, served by Cloudflare Pages behind Cloudflare Access."""
import json
import re

from lab import lab_score, pages
from lab.catalog import Comp

H = 3_600_000
START = 1_797_400_000_000
NOW = START + 5 * 24 * H
COMPS = {"p-jhin": Comp("p-jhin", "Classical Jhin", ()), "p-x": Comp("p-x", "Draven <Kai'Sa> & co", ())}
PLAYERS = [pages.Player("tobsss", "Tobsss", ("Tobsss#BOIS",))]


def board(group, hours, place, comp="p-jhin", puuid="c1", riot_id="Climber#NA1"):
    return {"group": group, "climber": group == "climber", "ms": START + hours * H, "placement": place, "comp": comp,
            "match": "exact", "variant": "main", "puuid": puuid, "riot_id": riot_id}


def payload(html: str) -> dict:
    m = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)
    return json.loads(m.group(1))


def test_page_shows_the_player_next_to_climbers():
    boards = [board("climber", 5, 1, puuid="c1"), board("climber", 6, 3, puuid="c2"),
              board("me", 7, 2, puuid="me", riot_id="Tobsss#BOIS")]
    html = pages.render_page(PLAYERS[0], pages.player_rows(boards, COMPS, "19.2", START, NOW), "19.2",
                             "2026-12-26T10:00:00Z")
    d = payload(html)
    assert d["player"] == "Tobsss" and d["patch"] == "19.2" and d["updated"] == "2026-12-26T10:00:00Z"
    row = next(r for r in d["rows"] if r["comp"] == "Classical Jhin" and r["window"] == "whole patch")
    assert (row["cg"], row["cp"], row["cavg"], row["cwin"]) == (2, 2, 2.0, 50.0)
    assert (row["mg"], row["mavg"], row["mtop4"]) == (1, 2.0, 100.0)


def test_page_never_carries_boards_ids_or_other_players():
    boards = [board("climber", 5, 1, puuid="secret-puuid", riot_id="Hidden#KR1"), board("me", 7, 2, puuid="me")]
    html = pages.render_page(PLAYERS[0], pages.player_rows(boards, COMPS, "19.2", START, NOW), "19.2", "x")
    for leak in ("secret-puuid", "Hidden#KR1", "p-jhin", "puuid", "units_json", "traits_json", "signature"):
        assert leak not in html
    assert "isn't endorsed by Riot Games" in html
    assert '<meta name="robots" content="noindex' in html


def test_comp_names_are_escaped_inside_the_page():
    rows = pages.player_rows([board("climber", 5, 1, comp="p-x")], COMPS, "19.2", START, NOW)
    html = pages.render_page(PLAYERS[0], rows, "19.2", "x")
    assert "<Kai'Sa>" not in html.split('id="data">')[1].split("</script>")[0]  # no raw "<" inside the JSON
    assert payload(html)["rows"][0]["comp"] == "Draven <Kai'Sa> & co"


def test_player_label_is_escaped_in_the_html():
    p = pages.Player("x", "<b>evil</b>", ("X#1",))
    html = pages.render_page(p, [], "19.2", "x")
    assert "<b>evil</b>" not in html


def test_player_boards_come_from_their_own_riot_ids_only():
    raw = [{"climber": False, "riot_id": "Tobsss#BOIS"}, {"climber": False, "riot_id": "Other#BR1"},
           {"climber": True, "riot_id": "Climber#NA1"}]
    got = pages.split_for_player(raw, PLAYERS[0])
    assert [(x["group"], x["riot_id"]) for x in got] == [("me", "Tobsss#BOIS"), ("climber", "Climber#NA1")]


def test_build_site_writes_one_folder_per_player_and_an_empty_landing(tmp_path):
    boards = [board("climber", 5, 1), board("me", 7, 2, puuid="me", riot_id="Tobsss#BOIS")]
    n = pages.build_site(boards, PLAYERS, COMPS, "19.2", START, NOW, "2026-12-26T10:00:00Z", str(tmp_path),
                         host="lab.example.com")
    assert n == 1
    page = (tmp_path / "p" / "tobsss" / "index.html").read_text(encoding="utf-8")
    assert payload(page)["player"] == "Tobsss"
    landing = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "Classical Jhin" not in landing and "Tobsss" not in landing
    assert "Disallow: /" in (tmp_path / "robots.txt").read_text()


def test_worker_redirects_every_other_host_to_the_protected_domain(tmp_path):
    pages.build_site([], PLAYERS, COMPS, "19.2", START, NOW, "x", str(tmp_path), host="lab.example.com")
    worker = (tmp_path / "_worker.js").read_text()
    assert "lab.example.com" in worker and "Response.redirect" in worker and "env.ASSETS.fetch" in worker


def test_players_from_env_add_testers_to_tobsss(monkeypatch):
    monkeypatch.setenv("PAGES_TESTERS", json.dumps([{"slug": "amigo", "label": "Amigo", "riot_ids": ["Amigo#BR1"]}]))
    got = pages.players_from_env()
    assert [p.slug for p in got] == ["tobsss", "amigo"]
    assert got[1].riot_ids == ("Amigo#BR1",)


def test_bad_tester_slug_is_refused(monkeypatch):
    monkeypatch.setenv("PAGES_TESTERS", json.dumps([{"slug": "../etc", "label": "x", "riot_ids": ["X#1"]}]))
    assert [p.slug for p in pages.players_from_env()] == ["tobsss"]


def test_set_stats_add_stored_boards_to_rolled_up_totals():
    me = [board("me", 5, 2, puuid="me", riot_id="Tobsss#BOIS"), board("me", 100, 4, puuid="me", riot_id="Tobsss#BOIS"),
          board("me", -30 * 24, 8, puuid="me", riot_id="Tobsss#BOIS")]  # before the set started: left out
    totals = [("tobsss#bois", "19.1", "p-jhin", 9, 27, 6, 2), ("tobsss#bois", "18.4", "p-jhin", 5, 10, 5, 1),
              ("tobsss#bois", "19.1", "p-gone", 3, 9, 2, 0)]  # not in the catalog any more: left out
    s = pages.set_stats(me, totals, COMPS, "19.2", START - 14 * 24 * H, NOW)
    assert s == {"Classical Jhin": {"sg": 11, "savg": 3.0, "stop4": 72.7, "swin": 18.2, "r7": 2}}


def test_recent_games_are_the_last_7_days_only():
    me = [board("me", 1, 2, puuid="me", riot_id="Tobsss#BOIS")]
    s = pages.set_stats(me, [], COMPS, "19.2", START, START + 10 * 24 * H)
    assert s["Classical Jhin"]["r7"] == 0 and s["Classical Jhin"]["sg"] == 1


def test_page_carries_whole_set_numbers_and_the_three_badges():
    totals = {"tobsss": [("tobsss#bois", "19.1", "p-jhin", 9, 27, 6, 2)]}
    pages.build_site([board("climber", 5, 1)], PLAYERS, COMPS, "19.2", START, NOW, "x", "/tmp/site-test",
                     totals=totals, set_start_ms=START - 14 * 24 * H)
    html = open("/tmp/site-test/p/tobsss/index.html", encoding="utf-8").read()
    assert payload(html)["mine"] == {"Classical Jhin": {"sg": 9, "savg": 3.0, "stop4": 66.7, "swin": 22.2, "r7": 0}}
    for word in ("Learn", "Revisit", "In rotation", 'id="you"', "Whole set"):
        assert word in html


UNITS = {"units": {"jhin": {"name": "Jhin", "cost": 4, "traits": ["Classical", "Trickshot"]},
                   "thresh": {"name": "Thresh", "cost": 3, "traits": ["Classical", "Bodyguard"]},
                   "vlad": {"name": "Vladimir", "cost": 2, "traits": ["Classical", "Goth"]},
                   "galio": {"name": "Galio", "cost": 1, "traits": ["Jazz", "Bodyguard"]}},
         "traits": {"Classical": {"breakpoints": [2, 3, 4]}, "Bodyguard": {"breakpoints": [2, 4]},
                    "Trickshot": {"breakpoints": [2, 4]}, "Goth": {"breakpoints": [2]}, "Jazz": {"breakpoints": [3]}}}


def _comp_with_board():
    from lab.catalog import Signature
    main = Signature("main", frozenset({"Jhin", "Thresh", "Vladimir", "Galio"}), frozenset({"Jhin", "Thresh"}))
    alt = Signature("alt", frozenset({"Jhin", "Secret"}), frozenset({"Jhin"}))
    return Comp("p-jhin", "Classical Jhin", (main, alt), "Level 8", "Fast 8",
                "https://tftacademy.com/tierlist/comps/set-19-classical", ("TFT Academy", "TFTLab"))


def test_comp_info_shows_the_main_board_by_cost_traits_sites_and_guide():
    info = pages.comp_info({"p-jhin": _comp_with_board()}, UNITS)
    assert info == {"Classical Jhin": {
        "type": "Fast 8",
        "units": [{"n": "Galio", "c": 1, "k": 0}, {"n": "Vladimir", "c": 2, "k": 0}, {"n": "Thresh", "c": 3, "k": 1},
                  {"n": "Jhin", "c": 4, "k": 1}],
        "emblems": [], "traits": [[3, "Classical"], [2, "Bodyguard"]],
        "sites": ["TFT Academy", "TFTLab"],
        "guides": [{"site": "TFT Academy", "url": "https://tftacademy.com/tierlist/comps/set-19-classical"}],
        "sit": False}}


def test_comp_info_never_shows_variants_and_drops_unknown_link_hosts():
    c = _comp_with_board()
    c2 = Comp(c.page_id, c.name, c.signatures, c.ctype, c.type_label, "https://evil.example/x", c.listed_by)
    info = pages.comp_info({"p-jhin": c2}, UNITS)["Classical Jhin"]
    assert info["guides"] == [] and "Secret" not in json.dumps(info)


def test_page_carries_comp_info_and_the_panel():
    pages.build_site([board("climber", 5, 1)], PLAYERS, {"p-jhin": _comp_with_board()}, "19.2", START, NOW, "x",
                     "/tmp/site-info", units=UNITS)
    html = open("/tmp/site-info/p/tobsss/index.html", encoding="utf-8").read()
    assert payload(html)["info"]["Classical Jhin"]["type"] == "Fast 8"
    assert "Secret" not in html and "p-jhin" not in html and "Click a comp" in html
    assert "the units that hold the items" in html


def test_guide_links_replace_the_single_link_and_emblems_count_in_traits():
    c = _comp_with_board()
    c2 = Comp(c.page_id, c.name, c.signatures, c.ctype, c.type_label, c.guide_url, c.listed_by,
              ("https://www.tftable.cc/x", "https://tftflow.com/y", "https://evil.example/z", "https://www.tftable.cc/x"),
              ("Goth", "Made Up"))
    info = pages.comp_info({"p-jhin": c2}, UNITS)["Classical Jhin"]
    assert [g["site"] for g in info["guides"]] == ["TFTable", "TFT Flow"]
    assert info["emblems"] == ["Goth"] and [2, "Goth"] in info["traits"]


def test_page_has_english_and_portuguese_text():
    html = pages.render_page(PLAYERS[0], [], "19.2", "x")
    for s in ('data-lang="pt"', "Jogos dos climbers", "Aprender", "Revisitar", "Na rotação", "Percussionista Veloz", "Disparador Elusivo", "Guarda-Costas",
              "as unidades que carregam os itens", "Treino", "Análise", "In rotation"):
        assert s in html


def test_page_windows_are_entire_patch_5_days_3_days_and_24h():
    w = pages.page_windows(START, NOW)
    assert list(w) == ["whole patch", "last 5 days", "last 3 days", "last 24h"]
    assert w["last 24h"] == (NOW - 24 * H, NOW) and w["whole patch"] == (START, NOW)
    rows = pages.player_rows([board("climber", 5, 1)], COMPS, "19.2", START, NOW)
    assert {r["window"] for r in rows} <= set(w)


def test_page_has_three_tabs_one_climber_bar_help_and_theme_toggle():
    html = pages.render_page(PLAYERS[0], [], "19.2", "x")
    for s in ('id="tab-practice"', 'id="tab-meta"', 'id="tab-review"', 'id="climberbar"', 'id="types"', 'id="sit"',
              'id="theme"', 'class="help"', 'data-v="last 24h"', "lab-theme", "Como ler", 'id="plist"', 'id="drawer"',
              'id="mtable"', 'id="rtable"', "Show situational comps", "Gap (points)"):
        assert s in html
    for gone in ('first 72h', 'data-v="rec"', "Rank by", "badged"):
        assert gone not in html


def test_practice_always_opens_first_and_the_tab_is_not_remembered():
    html = pages.render_page(PLAYERS[0], [], "19.2", "x")
    assert "S={tab:'practice'" in html and "lab-tab" not in html
    assert 'id="p-practice" role="tabpanel" aria-labelledby="tab-practice">' in html
    assert 'id="p-meta" role="tabpanel" aria-labelledby="tab-meta" hidden>' in html


def test_rows_carry_a_per_server_breakdown_that_adds_up_to_the_totals():
    b = [dict(board("climber", 5, 1, puuid="a"), platform="br1"), dict(board("climber", 6, 5, puuid="b"), platform="na1"),
         dict(board("climber", 7, 3, puuid="b"), platform="na1", variant="alt")]
    row = next(r for r in pages.player_rows(b, COMPS, "19.2", START, NOW) if r["window"] == "whole patch")
    assert row["reg"] == {"br1": [1, 1, 1, 1, 1, {"main": 1}], "na1": [2, 1, 8, 1, 0, {"main": 1, "alt": 1}]}
    assert (row["cg"], row["cp"]) == (3, 2)


def test_page_has_the_server_filter():
    html = pages.render_page(PLAYERS[0], [], "19.2", "x")
    assert 'id="servers"' in html and "Servidores" in html and "Servers" in html


def test_filter_pills_are_built_once_at_start_up_not_on_language_clicks():
    html = pages.render_page(PLAYERS[0], [], "19.2", "x")
    assert html.count("pills('servers'") == 1 and html.count("pills('types'") == 1
    assert "TYPE_SHORT[k]||k});\ntexts();applyTheme();draw();" in html


def test_page_carries_the_hidden_order_but_no_scores_or_weights():
    rows = pages.player_rows([dict(board("climber", 5, 1, puuid=f"p{i}"), platform="br1") for i in range(25)],
                             COMPS, "19.2", START, NOW)
    rk = lab_score.ranks(rows, ["br1"])
    html = pages.render_page(PLAYERS[0], rows, "19.2", "x", regs=["br1"], rk=rk)
    d = payload(html)
    assert d["rk"]["names"] == ["Classical Jhin"] and d["rk"]["order"]["whole patch"]["1"] == [0]
    assert set(d["rk"]) == {"names", "order"} and all(isinstance(i, int) for i in d["rk"]["order"]["whole patch"]["1"])
    for leak in ("weights", "percentile", "shrink", "LAB_SCORE"):
        assert leak not in html
