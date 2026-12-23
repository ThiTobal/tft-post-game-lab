"""Run logs of a public repo are public: no Riot IDs, PUUIDs, match IDs, Notion page IDs or request URLs in them."""
import logging

import pytest
import requests

from lab import climbers, comp_match, db, ingest, notion_sync as ns, riot

PAGE = "43d1686e-0000-4000-8000-0123456789ab"


class Resp:
    def __init__(self, status, body=None, text=""):
        self.status_code, self._body, self.text, self.headers = status, body, text, {}

    def json(self):
        return self._body


@pytest.fixture(autouse=True)
def fast(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(riot.time, "sleep", lambda s: None)
    monkeypatch.setattr(riot.limiter, "wait", lambda: None)


def test_riot_network_errors_do_not_log_the_url(monkeypatch, caplog):
    def down(url, **kw):
        raise requests.ConnectionError(f"Max retries exceeded with url: {url}")
    monkeypatch.setattr(riot.requests, "get", down)
    assert riot.get("https://x/by-riot-id/Climber/BR1", "k") is None
    assert "Climber" not in caplog.text and "ConnectionError" in caplog.text


def test_riot_api_errors_do_not_log_the_body(monkeypatch, caplog):
    monkeypatch.setattr(riot.requests, "get", lambda url, **kw: Resp(500, text="bad puuid SECRET-PUUID"))
    assert riot.get("https://x/SECRET-PUUID", "k") is None
    assert "SECRET-PUUID" not in caplog.text and "500" in caplog.text


@pytest.mark.parametrize("run", ["climbers", "ingest"])
def test_a_key_change_does_not_log_riot_ids(tmp_path, monkeypatch, caplog, run):
    conn = db.connect(str(tmp_path / "lab.db"))
    conn.execute("INSERT INTO puuids VALUES ('climber#br1', 'old')")

    def fake(url, key):
        if "/by-puuid/old/" in url:
            raise riot.PuuidUndecryptable("x")
        return {"puuid": "new"} if "by-riot-id" in url else []
    monkeypatch.setattr(riot, "get", fake)
    players = [("Climber", "BR1", "br1")]
    if run == "climbers":
        climbers.follow(conn, players, 0, "k")
    else:
        ingest.ingest(conn, players, 0, "k")
    assert "another Riot key" in caplog.text and "Climber" not in caplog.text and "climber#br1" not in caplog.text


def test_notion_errors_hide_page_ids_and_urls():
    err = requests.HTTPError(f"404 for url: https://api.notion.com/v1/blocks/{PAGE}/children")
    err.response = Resp(404, {"code": "object_not_found", "message": f"Could not find page with ID: {PAGE}."})
    assert ns._notion_error(err) == "HTTP 404: object_not_found Could not find page with ID: <id>."
    assert ns._notion_error(requests.ConnectionError(f"url: /v1/blocks/{PAGE}")) == "ConnectionError"


def test_failed_notion_read_is_one_redacted_line(monkeypatch, caplog, capsys):
    def boom():
        raise requests.ConnectionError(f"/v1/blocks/{PAGE}/children")
    monkeypatch.setattr(ns, "main", boom)
    assert ns.cli() == 1
    assert PAGE not in caplog.text + capsys.readouterr().out


def test_comp_pass_does_not_log_page_ids(caplog):
    class Notion:
        def pages_with_match_id(self):
            return [{"id": PAGE, "match_id": "BR1_777", "comp_ids": [], "comp_match": None, "ctype": None}]

        def call(self, *a):
            return {}
    game = {"comp_page_id": PAGE, "comp_match": "exact"}
    assert ns.comp_pass(Notion(), {"777": game}) == (1, 0)
    assert PAGE not in caplog.text and "777" not in caplog.text


def test_missing_notion_id_stops_the_sync_before_any_work(monkeypatch):
    monkeypatch.setenv("NOTION_TOKEN", "t")
    monkeypatch.delenv("NOTION_GAME_LOG_ID")
    with pytest.raises(RuntimeError, match="NOTION_GAME_LOG_ID is not set"):
        ns.main(["--db", "none.db"])


def test_match_summary_counts_boards_without_a_label(tmp_path, monkeypatch, caplog):
    """PBE boards have no label (NULL); sorting them next to text labels crashed the step after Dec 22."""
    path = str(tmp_path / "lab.db")
    conn = db.connect(path)
    for mid, platform in (("PBE1_1", "pbe1"), ("BR1_1", "br1")):
        conn.execute("INSERT INTO matches (match_id, puuid, riot_id, platform, game_datetime, placement, level,"
                     " traits_json, units_json) VALUES (?, 'p', 'a#b', ?, 1, 3, 8, '[]', '[]')", (mid, platform))
    conn.commit()
    conn.close()
    comp = comp_match.Comp("p", "C", (comp_match.catalog.Signature("main", frozenset({"Jhin"}), frozenset({"Jhin"})),))
    monkeypatch.setattr(comp_match.catalog, "load_catalog", lambda n, k: [comp])
    monkeypatch.setenv("NOTION_TOKEN", "t")
    assert comp_match.main(["--db", path]) == 0
    assert "no label (PBE) 1, unmatched 1" in caplog.text
