from lab import notion_sync as ns

DAY = "2026-11-22"


def game(mid, time, place, carry="Kayle", queue="Project PBE", **kw):
    g = {"match_id": mid, "time": f"{DAY}T{time}", "placement": place, "carry": carry, "tank": None,
         "core": "Flex", "ctype": "Level 8", "queue": queue, "phase": "PBE", "board": "level 8 ...",
         "lobby": "Lobby: ...", "ts_ms": ns.parse_ms(f"{DAY}T{time}-03:00")}
    g.update(kw)
    return g


def page(pid, place=None, date=DAY, mid="", carry=None, queue="Random PBE", status="to-review",
         created=f"{DAY}T23:00:00Z", has_board=False, title="Game 1"):
    return {"id": pid, "placement": place, "date": date, "match_id": mid, "carry": carry, "queue": queue,
            "status": status, "created": created, "has_board": has_board, "title": title}


def test_match_id_numeric_part():
    assert ns.mid_num("PBE_4536632511") == ns.mid_num("PBE1_4536632511") == ns.mid_num("4536632511") == "4536632511"


def test_matches_by_match_id_and_fills_time_and_board():
    acts = ns.plan([game("PBE1_4536632511", "22:19", 1, carry="Briar")],
                   [page("p25", place=1, mid="PBE_4536632511", carry="Viego")])
    assert acts == [{"op": "update", "page": "p25",
                     "props": {"date": "2026-11-22T22:19", "queue": "Project PBE"}, "board": True}]


def test_same_day_same_placement_uses_the_carry_to_pick_the_page():
    games = [game("PBE1_1", "08:48", 5, carry="Kayle"), game("PBE1_2", "11:51", 5, carry="Jhin")]
    pages = [page("g20", place=5, carry="Jhin"), page("g18", place=5, carry="Kayle")]
    acts = {a["page"]: a for a in ns.plan(games, pages)}
    assert acts["g18"]["props"]["match_id"] == "PBE1_1"
    assert acts["g20"]["props"]["match_id"] == "PBE1_2"


def test_unmatched_game_creates_an_auto_entry():
    acts = ns.plan([game("PBE1_9", "11:37", 2, carry="Neeko", core="K/DA", ctype="1-cost reroll")], [])
    assert len(acts) == 1 and acts[0]["op"] == "create"
    p = acts[0]["props"]
    assert p["title"] == "2026-11-22 11:37 (auto)" and p["status"] == "needs-input"
    assert p["carry"] == "Neeko" and p["match_id"] == "PBE1_9" and p["placement"] == 2


def test_keeps_tournament_practice_and_never_touches_status():
    acts = ns.plan([game("PBE1_3", "17:48", 4, queue="Random PBE")],
                   [page("g22", place=4, queue="Tournament practice", status="log only")])
    assert "queue" not in acts[0]["props"] and "status" not in acts[0]["props"]


def test_already_synced_page_is_left_alone():
    acts = ns.plan([game("PBE1_4", "12:29", 7)],
                   [page("g21", place=7, date="2026-11-22T12:29:00.000-03:00", mid="PBE1_4",
                         queue="Project PBE", has_board=True)])
    assert acts == []


def test_entry_without_date_matches_by_creation_time():
    acts = ns.plan([game("PBE1_5", "14:02", 5)], [page("g16", place=5, date=None, created="2026-11-22T17:08:00Z")])
    assert acts[0]["page"] == "g16" and acts[0]["props"]["date"] == "2026-11-22T14:02"


def test_parse_page_reads_the_game_log_properties():
    api = {"id": "abc", "created_time": "2026-11-22T11:42:00.000Z", "properties": {
        "Placement": {"type": "number", "number": 5},
        "Date": {"type": "date", "date": {"start": "2026-11-22"}},
        "Match ID": {"type": "rich_text", "rich_text": [{"plain_text": "PBE_123"}]},
        "Main carry": {"type": "select", "select": {"name": "Kayle"}},
        "Queue": {"type": "select", "select": {"name": "Random PBE"}},
        "Status": {"type": "select", "select": None}}}
    p = ns.parse_page(api)
    assert p == {"id": "abc", "placement": 5, "date": "2026-11-22", "match_id": "PBE_123", "carry": "Kayle",
                 "queue": "Random PBE", "status": None, "created": "2026-11-22T11:42:00.000Z", "has_board": None,
                 "title": "", "comp_ids": [], "comp_match": None, "ctype": None,
                 "level": None, "gold_left": None, "damage": None, "last_round": None}


def _p(bid, text, color="default"):
    return {"id": bid, "type": "paragraph",
            "paragraph": {"color": color, "rich_text": [{"plain_text": text}]}}


def test_board_block_ids_finds_only_the_three_auto_lines():
    blocks = [_p("a", "Story: I forced Graves."),
              _p("b", "Nov 23: synced by the lab sync.", color="gray"),
              _p("c", "Final board (auto): Graves 2★ ..."),
              _p("d", "PROJECT PBE Open lobby. Match ID PBE1_123."),
              _p("e", "My note: the Final board (auto) shows I was greedy.")]
    assert ns.board_block_ids(blocks) == ["b", "c", "d"]


def test_board_block_ids_leaves_a_page_without_the_auto_board_alone():
    assert ns.board_block_ids([_p("a", "Final board was weak, Match ID unknown.")]) == []


def test_cleanup_deletes_board_lines_only_on_pages_before_the_cutoff():
    class Fake:
        def __init__(self):
            self.deleted, self.asked = [], None
        def pages_before(self, iso):
            self.asked = iso
            return [{"id": "old"}]
        def children(self, page_id):
            return [_p("x", "Story"), _p("b", "Nov 01: synced by the lab sync.", color="gray"),
                    _p("c", "Final board (auto): ..."), _p("d", "Tier 1 lobby. Match ID BR1_9.")]
        def call(self, method, path, body=None):
            self.deleted.append((method, path))
    f = Fake()
    assert ns.cleanup(f, cutoff_ms=1795204800000) == 3  # Nov 20 2026 20:00 UTC
    assert f.asked == "2026-11-20T20:00:00Z"
    assert f.deleted == [("DELETE", "/blocks/b"), ("DELETE", "/blocks/c"), ("DELETE", "/blocks/d")]



def _db_with(tmp_path, platform, mid, riot_id="Tobsss#BOIS", counts=(0, 0, 0), boards=8, queue_id=None, game_type=None):
    import json
    from lab import db
    conn = db.connect(str(tmp_path / "lab.db"))
    units = [{"name": "TFT19_Viego", "star": 2, "items": []}]
    for n in range(boards):
        conn.execute("INSERT INTO matches (match_id, puuid, riot_id, platform, game_datetime, placement, level, gold_left,"
                     " traits_json, units_json, carry, tank) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     (mid, f"p{n}", riot_id if n == 0 else f"other{n}#x", platform, 1_764_680_000_000, n + 1, 8, 2,
                      "[]", json.dumps(units), None, None))
    conn.execute("INSERT INTO match_meta (match_id, game_datetime, set_number, tier1_count, game_version,"
                 " tier2_count, open_count, queue_id, game_type) VALUES (?,?,?,?,?,?,?,?,?)",
                 (mid, 1_764_680_000_000, 19, counts[0], "v", counts[1], counts[2], queue_id, game_type))
    conn.commit()
    return conn


def _games(conn, me):
    import json
    return ns.games_from_db(conn, json.load(open("units.json", encoding="utf-8")), {me}, since_ms=0)


def test_live_game_is_ranked_not_a_pbe_lobby(tmp_path):
    [g] = _games(_db_with(tmp_path, "br1", "BR1_1", queue_id=1100, game_type="standard"), "tobsss#bois")
    assert g["queue"] == "Ranked" and g["phase"] == "19.1"
    assert "PBE" not in g["lobby"]


def test_stored_live_game_without_queue_counts_as_ranked(tmp_path):
    [g] = _games(_db_with(tmp_path, "br1", "BR1_1"), "tobsss#bois")
    assert g["queue"] == "Ranked"


def test_normal_game_is_tournament_practice(tmp_path):
    [g] = _games(_db_with(tmp_path, "br1", "BR1_1", queue_id=1090, game_type="standard"), "tobsss#bois")
    assert g["queue"] == "Tournament practice"


def test_double_up_is_skipped(tmp_path):
    assert _games(_db_with(tmp_path, "br1", "BR1_1", queue_id=1160, game_type="pairs"), "tobsss#bois") == []


def test_any_other_queue_is_skipped_even_a_new_mode(tmp_path):
    assert _games(_db_with(tmp_path, "br1", "BR1_1", queue_id=1250, game_type="standard"), "tobsss#bois") == []


def test_tockers_trials_single_board_is_skipped(tmp_path):
    assert _games(_db_with(tmp_path, "br1", "BR1_1", boards=1), "tobsss#bois") == []


def test_pbe_game_keeps_the_lobby_line(tmp_path):
    [g] = _games(_db_with(tmp_path, "pbe1", "PBE1_1", riot_id="Tobsss#PBE", counts=(0, 0, 6)), "tobsss#pbe")
    assert g["queue"] == "Project PBE" and "PROJECT PBE (Open)" in g["lobby"]


def test_pbe_games_are_never_skipped_by_queue(tmp_path):
    conn = _db_with(tmp_path, "pbe1", "PBE1_1", riot_id="Tobsss#PBE", queue_id=6000)
    assert len(_games(conn, "tobsss#pbe")) == 1


# ---------- Phase 0 (Dec 21): Patch property + failures that don't hide ----------

def test_props_write_the_patch_property_not_phase():
    props = ns._props({"phase": "19.1", "title": "x"})
    assert props["Patch"] == {"select": {"name": "19.1"}}
    assert "Phase" not in props


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
    def json(self):
        return self._body


class _FailFirstCreate:
    """Fake Notion client: the first POST /pages fails the way Notion did since Dec 5, the rest succeed."""
    def __init__(self):
        self.calls = []
    def call(self, method, path, body=None):
        import requests
        self.calls.append((method, path))
        if method == "POST" and path == "/pages" and len(self.calls) == 1:
            err = requests.HTTPError("400 Client Error: Bad Request for url: https://api.notion.com/v1/pages")
            err.response = _Resp(400, {"object": "error", "code": "validation_error",
                                       "message": "Phase is not a property that exists."})
            raise err
        return {}


def _create(mid):
    g = game(mid, "10:00", 3)
    return {"op": "create", "game": g, "props": {"title": "t", "match_id": mid, "placement": 3, "phase": "19.1"}}


def test_apply_keeps_going_after_a_failed_create_and_counts_it(caplog):
    f = _FailFirstCreate()
    failed = ns.apply(f, [_create("BR1_1"), _create("BR1_2")], {})
    assert failed == 1
    assert [c for c in f.calls if c == ("POST", "/pages")] == [("POST", "/pages")] * 2
    assert "Phase is not a property that exists." in caplog.text


def test_failed_sync_is_written_to_the_step_summary(tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    ns.report_failures(failed=2, total=5)
    text = summary.read_text()
    assert "2 of 5" in text and "not synced" in text


def test_no_failures_writes_nothing(tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    ns.report_failures(failed=0, total=5)
    assert not summary.exists()


# ---------- Dec 21: titles continue Tobsss's "Game N" numbering ----------

def test_highest_game_number_ignores_other_titles():
    assert ns.highest_game_number(["Game 85", "Game 104", "Game 9", "2026-12-07 20:33 (auto)", "Ahri test", None]) == 104
    assert ns.highest_game_number([]) == 0


def test_new_games_get_the_next_numbers_in_the_order_they_were_played():
    games = [game("BR1_2", "22:21", 2), game("BR1_1", "20:33", 3)]
    actions = ns.plan(games, [])
    ns.number_titles(actions, start=105)
    assert [(a["props"]["match_id"], a["props"]["title"]) for a in actions] == [("BR1_1", "Game 105"), ("BR1_2", "Game 106")]


def test_auto_titled_page_is_renumbered_but_a_hand_titled_page_keeps_its_name():
    games = [game("BR1_1", "20:33", 3), game("BR1_2", "22:21", 2)]
    pages = [page("p-auto", place=3, mid="BR1_1", has_board=True, date=f"{DAY}T20:33", queue="Project PBE",
                  title=f"{DAY} 20:33 (auto)"),
             page("p-hand", place=2, mid="BR1_2", has_board=True, date=f"{DAY}T22:21", queue="Project PBE",
                  title="Game 99 – Jhin")]
    actions = ns.plan(games, pages)
    ns.number_titles(actions, start=105)
    assert actions == [{"op": "update", "page": "p-auto", "props": {"title": "Game 105"}, "board": False}]


# ---------- Workstream A: Level, Gold left, Last round, Damage to players ----------

def test_stage_round():
    cases = {None: None, 1: "1-1", 4: "1-4", 5: "2-1", 11: "2-7", 12: "3-1", 31: "5-6", 37: "6-5"}
    assert {r: ns.stage_round(r) for r in cases} == cases


def test_create_carries_level_gold_round_damage():
    g = game("BR1_7", "10:00", 3, level=8, gold_left=12, last_round="6-5", damage=147)
    [a] = ns.plan([g], [])
    props = ns._props(a["props"])
    assert props["Level"] == {"number": 8} and props["Gold left"] == {"number": 12}
    assert props["Damage to players"] == {"number": 147}
    assert props["Last round"] == {"rich_text": [{"text": {"content": "6-5"}}]}


def test_update_fills_only_empty_numbers():
    g = game("BR1_8", "10:00", 3, level=8, gold_left=12, last_round="6-5", damage=147)
    p = page("g8", place=3, mid="BR1_8", date=f"{DAY}T10:00:00.000-03:00", queue="Ranked", has_board=True)
    p.update({"level": 9, "gold_left": None, "last_round": "6-4", "damage": None})
    [a] = ns.plan([g], [p])
    assert a["props"] == {"gold_left": 12, "damage": 147}


def test_parse_page_reads_the_new_numbers():
    api = {"id": "x", "created_time": "2026-12-21T11:42:00.000Z", "properties": {
        "Level": {"number": 8}, "Gold left": {"number": 0}, "Damage to players": {"number": None},
        "Last round": {"rich_text": [{"plain_text": "5-6"}]}}}
    p = ns.parse_page(api)
    assert (p["level"], p["gold_left"], p["damage"], p["last_round"]) == (8, 0, None, "5-6")


def test_games_from_db_reads_round_and_damage(tmp_path):
    conn = _db_with(tmp_path, "br1", "BR1_1", queue_id=1100, game_type="standard")
    conn.execute("UPDATE matches SET last_round = 37, total_damage_to_players = 147 WHERE riot_id = 'Tobsss#BOIS'")
    [g] = _games(conn, "tobsss#bois")
    assert (g["level"], g["gold_left"], g["last_round"], g["damage"]) == (8, 2, "6-5", 147)


# ---------- Workstream A: Comp + Comp match (Task 6) ----------
JHIN = "00000000-0000-4000-8000-0000000000a1"
VAYNE = "00000000-0000-4000-8000-0000000000a2"


def test_create_sets_comp_and_label():
    [a] = ns.plan([game("BR1_9", "10:00", 2, comp_page_id=JHIN, comp_match="exact", core="Classical")], [])
    props = ns._props(a["props"])
    assert props["Comp"] == {"relation": [{"id": JHIN}]} and props["Comp match"] == {"select": {"name": "exact"}}
    assert props["Core synergy"] == {"select": {"name": "Classical"}}


def test_create_unmatched_sets_flex_and_no_comp():
    [a] = ns.plan([game("BR1_9", "10:00", 5, comp_page_id=None, comp_match="unmatched", core="Rock")], [])
    props = ns._props(a["props"])
    assert props["Comp"] == {"relation": []} and props["Comp match"] == {"select": {"name": "unmatched"}}
    assert props["Core synergy"] == {"select": {"name": "Flex"}}


def test_create_before_any_matching_leaves_comp_out():
    [a] = ns.plan([game("BR1_9", "10:00", 5, comp_page_id=None, comp_match=None)], [])
    assert "Comp" not in ns._props(a["props"]) and "Comp match" not in ns._props(a["props"])


def _cpage(comp_ids=(), comp_match=None):
    return {"id": "pg", "comp_ids": list(comp_ids), "comp_match": comp_match}


def test_set_by_tobsss_is_never_touched():
    g = {"comp_page_id": VAYNE, "comp_match": "exact"}
    assert ns.comp_props(_cpage([JHIN], "set by Tobsss"), g) == {}
    assert ns.comp_props(_cpage([], "set by Tobsss"), g) == {}


def test_existing_comp_without_label_is_treated_as_his():
    g = {"comp_page_id": VAYNE, "comp_match": "exact"}
    assert ns.comp_props(_cpage([JHIN, VAYNE]), g) == {"comp_match": "set by Tobsss"}


def test_lab_owned_label_is_updated_when_match_changes():
    g = {"comp_page_id": VAYNE, "comp_match": "likely"}
    assert ns.comp_props(_cpage([JHIN], "exact"), g) == {"comp": VAYNE, "comp_match": "likely"}
    assert ns.comp_props(_cpage([], None), g) == {"comp": VAYNE, "comp_match": "likely"}
    assert ns.comp_props(_cpage([VAYNE.replace("-", "")], "likely"), g) == {}  # same page, other id spelling
    assert ns.comp_props(_cpage([JHIN], "exact"), {"comp_page_id": None, "comp_match": "unmatched"}) \
        == {"comp": None, "comp_match": "unmatched"}


def test_unmatched_game_never_changes_core_synergy_on_update():
    props = ns.comp_props(_cpage([], None), {"comp_page_id": None, "comp_match": "unmatched"})
    assert "core" not in props


def test_game_not_matched_yet_changes_nothing():
    assert ns.comp_props(_cpage([JHIN], "exact"), {"comp_page_id": None, "comp_match": None}) == {}


def test_parse_page_reads_comp_and_label():
    api = {"id": "x", "created_time": "2026-12-21T11:42:00.000Z", "properties": {
        "Comp": {"relation": [{"id": JHIN}], "has_more": False}, "Comp match": {"select": {"name": "likely"}}}}
    p = ns.parse_page(api)
    assert p["comp_ids"] == [JHIN] and p["comp_match"] == "likely"


class _CompNotion:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def pages_with_match_id(self):
        return self.pages

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        return {}


def test_comp_pass_updates_pages_older_than_the_window():
    old = {"id": "old", "match_id": "BR1_1000000001", "comp_ids": [], "comp_match": None}  # Game 73, Dec 4
    n = _CompNotion([old])
    games = {"1000000001": {"comp_page_id": JHIN, "comp_match": "exact"}}
    assert ns.comp_pass(n, games) == (1, 0)
    assert n.calls == [("PATCH", "/pages/old", {"properties": {
        "Comp": {"relation": [{"id": JHIN}]}, "Comp match": {"select": {"name": "exact"}}}})]


def test_comp_pass_skips_pages_not_in_db():
    n = _CompNotion([{"id": "gone", "match_id": "BR1_1", "comp_ids": [], "comp_match": None}])
    assert ns.comp_pass(n, {}) == (0, 0) and n.calls == []


def test_comp_pass_counts_failures_and_keeps_going():
    class Failing(_CompNotion):
        def call(self, method, path, body=None):
            super().call(method, path, body)
            if path == "/pages/a":
                raise RuntimeError("HTTP 400")
            return {}
    pages = [{"id": i, "match_id": f"BR1_{i}", "comp_ids": [], "comp_match": None} for i in ("a", "b")]
    games = {"a": {"comp_page_id": JHIN, "comp_match": "exact"}, "b": {"comp_page_id": JHIN, "comp_match": "exact"}}
    assert ns.comp_pass(Failing(pages), games) == (2, 1)


def test_games_from_db_carries_comp_labels(tmp_path):
    conn = _db_with(tmp_path, "br1", "BR1_1", queue_id=1100, game_type="standard")
    conn.execute("UPDATE matches SET comp_page_id = ?, comp_match = 'exact' WHERE riot_id = 'Tobsss#BOIS'", (JHIN,))
    [g] = _games(conn, "tobsss#bois")
    assert (g["comp_page_id"], g["comp_match"]) == (JHIN, "exact")


def test_comp_pass_dry_run_writes_nothing():
    n = _CompNotion([{"id": "p", "match_id": "BR1_1", "comp_ids": [], "comp_match": None}])
    assert ns.comp_pass(n, {"1": {"comp_page_id": JHIN, "comp_match": "exact"}}, write=False) == (1, 0)
    assert n.calls == []


def test_comp_the_lab_could_not_have_written_is_his():
    g = {"comp_page_id": None, "comp_match": "unmatched"}
    assert ns.comp_props(_cpage([JHIN], "unmatched"), g) == {"comp_match": "set by Tobsss"}   # he added a comp
    assert ns.comp_props(_cpage([JHIN, VAYNE], "exact"), {"comp_page_id": JHIN, "comp_match": "exact"}) \
        == {"comp_match": "set by Tobsss"}                                                      # two comps


# ---------- matcher v2: Comp type from the matched comp (Dec 22) ----------

def test_create_takes_comp_type_from_the_matched_comp():
    g = game("BR1_9", "10:00", 2, comp_page_id=JHIN, comp_match="exact", comp_type="Level 8", ctype="Fast 9")
    [a] = ns.plan([g], [])
    assert ns._props(a["props"])["Comp type"] == {"select": {"name": "Level 8"}}


def test_create_unmatched_keeps_the_guessed_comp_type():
    g = game("BR1_9", "10:00", 5, comp_page_id=None, comp_match="unmatched", comp_type=None, ctype="Fast 9")
    [a] = ns.plan([g], [])
    assert ns._props(a["props"])["Comp type"] == {"select": {"name": "Fast 9"}}


def _tpage(comp_ids=(), comp_match=None, ctype=None):
    return {"id": "pg", "comp_ids": list(comp_ids), "comp_match": comp_match, "ctype": ctype}


def test_comp_pass_sets_comp_type_over_the_labs_own_guess():
    g = {"comp_page_id": JHIN, "comp_match": "exact", "comp_type": "Level 8", "ctype": "Fast 9"}
    assert ns.comp_props(_tpage([], None, "Fast 9"), g) == {"comp": JHIN, "comp_match": "exact", "ctype": "Level 8"}
    assert ns.comp_props(_tpage([], None, None), g)["ctype"] == "Level 8"


def test_comp_pass_never_overwrites_a_comp_type_tobsss_set():
    g = {"comp_page_id": JHIN, "comp_match": "exact", "comp_type": "Level 8", "ctype": "Fast 9"}
    assert "ctype" not in ns.comp_props(_tpage([], None, "Augment enabled"), g)


def test_comp_type_alone_is_fixed_when_the_comp_is_already_right():
    g = {"comp_page_id": JHIN, "comp_match": "exact", "comp_type": "Level 8", "ctype": "Fast 9"}
    assert ns.comp_props(_tpage([JHIN], "exact", "Fast 9"), g) == {"ctype": "Level 8"}
    assert ns.comp_props(_tpage([JHIN], "exact", "Level 8"), g) == {}


def test_set_by_tobsss_page_never_gets_a_comp_type():
    g = {"comp_page_id": JHIN, "comp_match": "exact", "comp_type": "Level 8", "ctype": "Fast 9"}
    assert ns.comp_props(_tpage([VAYNE], "set by Tobsss", "Fast 9"), g) == {}


def test_parse_page_reads_comp_type():
    api = {"id": "x", "created_time": "2026-12-21T11:42:00.000Z",
           "properties": {"Comp type": {"select": {"name": "Level 8"}}}}
    assert ns.parse_page(api)["ctype"] == "Level 8"


def test_games_from_db_carries_comp_type(tmp_path):
    conn = _db_with(tmp_path, "br1", "BR1_1", queue_id=1100, game_type="standard")
    conn.execute("UPDATE matches SET comp_page_id = ?, comp_match = 'exact', comp_type = 'Level 8'"
                 " WHERE riot_id = 'Tobsss#BOIS'", (JHIN,))
    [g] = _games(conn, "tobsss#bois")
    assert g["comp_type"] == "Level 8"
