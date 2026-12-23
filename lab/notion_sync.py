"""Sync Tobsss's finished games from lab.db into the Notion Game Log (runs in the GitHub Action after ingest).

Rules (Notion "Sync instructions", agreed with Tobsss):
- Match a game to a Game Log entry by Match ID (numeric part only, prefix optional), else by same day +
  same Placement (Main carry breaks ties), else, for entries with no Date, by creation time near the game.
- On his entries fill only what's empty or incomplete: Match ID, Placement, Date time, and Queue when it's
  still Random PBE / Project PBE (never Tournament practice or Ranked). Never change Status or his text.
  Append the "Final board (auto)" block once.
- A game with no entry gets an entry titled "Game N" (next number after the highest "Game N" in the log, in play
  order), Status needs-input, with guessed carry/tank/synergy/type. Older "<date> <time> (auto)" titles are renumbered
  the same way; any other title (Tobsss's own) is never changed.
- Retention: on entries from before the previous major patch (lab.db.retention_cutoff), delete the three
  lines this sync wrote (gray "lab sync" note, "Final board (auto)", lobby + Match ID). Nothing else.
Dry run by default: prints the plan. --write applies it.
"""
import argparse
import datetime as dt
import json
import logging
import os
import re
import sqlite3
import time

from lab import carry as carry_mod, db, lines

TZ = dt.timezone(dt.timedelta(hours=-3))  # America/Sao_Paulo (no DST since 2019)
GAME_LOG_ENV = "NOTION_GAME_LOG_ID"  # the Game Log's data source ID (a repository secret, never in code)
API = "https://api.notion.com/v1"
NOTION_VERSION = "2025-09-03"
LOBBY_QUEUES = {None, "Random PBE", "Project PBE"}  # queues the sync may correct


def data_source_id(env: str) -> str:
    """A Notion data source ID from the environment."""
    value = os.environ.get(env, "").strip()
    if not value:
        raise RuntimeError(f"{env} is not set")
    return value


def mid_num(match_id: str | None) -> str:
    return (match_id or "").strip().split("_")[-1]


def stage_round(last_round: int | None) -> str | None:
    """Riot's round number -> "stage-round": stage 1 has 4 rounds, every later stage 7 (5 -> "2-1", 37 -> "6-5")."""
    if last_round is None:
        return None
    if last_round <= 4:
        return f"1-{last_round}"
    return f"{2 + (last_round - 5) // 7}-{(last_round - 5) % 7 + 1}"


NUMBERS = ("level", "gold_left", "last_round", "damage")  # written on create; on update only into empty fields


def parse_ms(iso: str) -> int:
    return int(dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)


def _match(g: dict, pool: list[dict]) -> dict | None:
    """Pick the page for game g from unmatched pages (see module rules)."""
    for p in pool:
        if p["match_id"] and mid_num(p["match_id"]) == mid_num(g["match_id"]):
            return p
    day = g["time"][:10]
    cands = []
    for p in pool:
        if p["match_id"] or p["placement"] != g["placement"]:
            continue
        if p["date"]:
            if p["date"][:10] == day:
                cands.append(p)
        elif -3_600_000 <= parse_ms(p["created"]) - g["ts_ms"] <= 4 * 3_600_000:
            cands.append(p)
    if not cands:
        return None
    same_carry = [p for p in cands if p["carry"] and p["carry"] == g["carry"]]
    return sorted(same_carry or cands, key=lambda p: p["created"])[0]


AUTO_TITLE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2} \(auto\)$")
GAME_TITLE = re.compile(r"^Game (\d+)\b")


def highest_game_number(titles) -> int:
    """Highest N among titles like "Game 104" (Tobsss's numbering); 0 if none."""
    nums = [int(m.group(1)) for t in titles if t and (m := GAME_TITLE.match(t))]
    return max(nums, default=0)


def number_titles(actions: list[dict], start: int) -> None:
    """Give new entries and old "(auto)"-titled ones "Game N" titles from `start`, in the order the games were played."""
    todo = [a for a in actions if a["op"] == "create" or ("title" in a["props"] and a["props"]["title"] is None)]
    todo.sort(key=lambda a: a.get("_time") or a["props"]["date"])
    for n, a in enumerate(todo, start):
        a["props"]["title"] = f"Game {n}"
    for a in actions:
        a.pop("_time", None)


def plan(games: list[dict], pages: list[dict]) -> list[dict]:
    pool = list(pages)
    actions = []
    for g in sorted(games, key=lambda g: g["time"]):
        p = _match(g, pool)
        if p is None:
            day, hm = g["time"][:10], g["time"][11:16]
            actions.append({"op": "create", "props": {
                "title": f"{day} {hm} (auto)", "date": g["time"], "phase": g["phase"], "queue": g["queue"],
                "placement": g["placement"], "match_id": g["match_id"], "status": "needs-input",
                "carry": g["carry"], "tank": g["tank"], "core": g["core"],
                "ctype": g.get("comp_type") or g["ctype"],
                **{k: g[k] for k in NUMBERS if g.get(k) is not None},
                **({"comp": g.get("comp_page_id"), "comp_match": g["comp_match"]} if g.get("comp_match") else {}),
                **({"core": "Flex"} if g.get("comp_match") == "unmatched" else {})}, "game": g})
            continue
        pool.remove(p)
        props = {}
        if not p["match_id"]:
            props["match_id"] = g["match_id"]
        if p["placement"] is None:
            props["placement"] = g["placement"]
        if not p["date"] or len(p["date"]) <= 10:
            props["date"] = g["time"]
        for k in NUMBERS:
            if g.get(k) is not None and p.get(k) is None:
                props[k] = g[k]
        if p["queue"] in LOBBY_QUEUES and p["queue"] != g["queue"]:
            props["queue"] = g["queue"]
        renumber = bool(AUTO_TITLE.match(p.get("title") or ""))
        if renumber:
            props["title"] = None  # filled by number_titles
        board = not p["has_board"]
        if props or board:
            a = {"op": "update", "page": p["id"], "props": props, "board": board}
            if renumber:
                a["_time"] = g["time"]
            actions.append(a)
    for a in actions:  # keep tests/readers simple: the game is only needed for building blocks
        if a["op"] == "update":
            a.pop("game", None)
    return actions


def parse_page(api_page: dict) -> dict:
    pr = api_page["properties"]

    def sel(name):
        v = (pr.get(name) or {}).get("select")
        return v["name"] if v else None

    def num(name):
        return (pr.get(name) or {}).get("number")

    rich = (pr.get("Match ID") or {}).get("rich_text") or []
    title = "".join(r.get("plain_text", "") for r in (pr.get("Game") or {}).get("title") or [])
    date = ((pr.get("Date") or {}).get("date") or {}).get("start")
    return {"id": api_page["id"], "placement": (pr.get("Placement") or {}).get("number"), "date": date,
            "match_id": "".join(r.get("plain_text", "") for r in rich), "carry": sel("Main carry"),
            "queue": sel("Queue"), "status": sel("Status"), "created": api_page["created_time"], "has_board": None,
            "title": title, "comp_ids": [r["id"] for r in (pr.get("Comp") or {}).get("relation") or []],
            "comp_match": sel("Comp match"), "ctype": sel("Comp type"), "level": num("Level"), "gold_left": num("Gold left"), "damage": num("Damage to players"),
            "last_round": "".join(r.get("plain_text", "") for r in (pr.get("Last round") or {}).get("rich_text") or [])
            or None}


# ---------- reading lab.db ----------

def _item_name(i: str, table: dict, trait_api: dict) -> str:
    names = table["items"]
    if i in names:
        return names[i]
    if "Artifact_" in i:
        return i.split("Artifact_")[1] + " (artifact)"
    if "Radiant" in i:
        return names.get(i.replace("_Radiant", "").replace("Radiant", ""), i) + " (Radiant)"
    if i.endswith("_Emblem"):
        k = i[:-7].lower()
        return next((v for a, v in trait_api.items() if a.lower() == k), i[:-7]) + " Emblem"
    return carry_mod._item(i)


RANKED_QUEUE, NORMAL_QUEUE = 1100, 1090


def skipped(queue_id: int | None, game_type: str | None, boards: int) -> bool:
    """Tobsss logs only ranked and normal games (Dec 2): normals are his scrims and championships. Any other
    queue (Double Up, Tocker's Trials, modes added later) is skipped. Rows stored before queues were saved
    have no queue_id: those count only with all 8 boards (Tocker's Trials has one). Live games only: PROJECT
    PBE lobbies may use another queue, so PBE games are never skipped."""
    if queue_id is None:
        return boards < 8 or game_type == "pairs"
    return queue_id not in (RANKED_QUEUE, NORMAL_QUEUE)


def games_from_db(conn: sqlite3.Connection, table: dict, me: set[str], since_ms: int) -> list[dict]:
    trait_api = {v["api"]: k for k, v in table["traits"].items() if v.get("api")}
    out = []
    rows = conn.execute(
        "SELECT m.match_id, m.riot_id, m.platform, m.game_datetime, m.placement, m.level, m.gold_left, "
        "m.traits_json, m.units_json, m.tank, m.last_round, m.total_damage_to_players, m.comp_page_id, m.comp_match, m.comp_type, "
        "mm.tier1_count, mm.tier2_count, mm.open_count, "
        "mm.queue_id, mm.game_type, (SELECT COUNT(*) FROM matches x WHERE x.match_id = m.match_id) "
        "FROM matches m JOIN match_meta mm USING(match_id) WHERE m.game_datetime >= ?", (since_ms,))
    for (mid, rid, platform, ts, place, level, gold, traits_json, units_json, tank, last_round, damage, comp_page, comp_label, comp_type, t1, t2, op,
         queue_id, game_type, boards) in rows:
        if rid.lower() not in me or (platform != "pbe1" and skipped(queue_id, game_type, boards)):
            continue
        units = json.loads(units_json)
        c, core, ctype = lines.classify(units, level, table)
        parts = []
        for u in units:
            nm = table["units"].get(carry_mod.key(u["name"]), {}).get("name", u["name"])
            s = f"{nm} {u.get('star', 1)}★"
            if u.get("items"):
                s += " (" + " + ".join(_item_name(i, table, trait_api) for i in u["items"]) + ")"
            parts.append(s)
        traits = [trait_api[t] for t in json.loads(traits_json) if t in trait_api]
        reg = t1 + t2 + op
        if reg >= lines.PROJECT_LOBBY:
            div = max([("Tier 1", t1), ("Tier 2", t2), ("Open", op)], key=lambda x: x[1])[0]
            lobby = f"Lobby: PROJECT PBE ({div}), {reg} of 8 registered (Tier 1 {t1}, Tier 2 {t2}, Open {op})."
            queue = "Project PBE"
        else:
            lobby, queue = f"Lobby: random PBE lobby ({reg} of 8 registered).", "Random PBE"
        if platform != "pbe1":
            # Older rows have no queue: count them as ranked. Normals are scrims / championships for Tobsss.
            ranked = queue_id in (None, RANKED_QUEUE)
            lobby = f"Lobby: live {'ranked' if ranked else f'queue {queue_id}'} game ({platform.upper()})."
            queue = "Ranked" if ranked else "Tournament practice"
        out.append({"match_id": mid, "time": dt.datetime.fromtimestamp(ts / 1000, TZ).strftime("%Y-%m-%dT%H:%M"),
                    "ts_ms": ts, "placement": place, "carry": c, "tank": tank, "core": core, "ctype": ctype,
                    "queue": queue, "phase": "PBE" if platform == "pbe1" else "19.1",
                    "board": f"level {level}, {gold} gold left. Active traits: {', '.join(traits)}. "
                             f"Units: {', '.join(parts)}.",
                    "lobby": lobby, "level": level, "gold_left": gold, "last_round": stage_round(last_round),
                    "damage": damage, "comp_page_id": comp_page, "comp_match": comp_label,
                    "comp_type": comp_type})
    return out


# ---------- Notion API ----------

class Notion:
    def __init__(self, token: str, session=None):
        import requests
        self.s = session or requests.Session()
        self.h = {"Authorization": f"Bearer {token}", "Notion-Version": NOTION_VERSION,
                  "Content-Type": "application/json"}

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        for attempt in range(4):
            r = self.s.request(method, API + path, headers=self.h, json=body, timeout=30)
            if r.status_code == 429:
                time.sleep(float(r.headers.get("Retry-After", 1)))
                continue
            r.raise_for_status()
            return r.json()
        r.raise_for_status()

    def recent_pages(self, since_iso: str) -> list[dict]:
        body = {"page_size": 100, "filter": {"or": [
            {"timestamp": "created_time", "created_time": {"on_or_after": since_iso}},
            {"property": "Date", "date": {"on_or_after": since_iso[:10]}}]}}
        pages, cursor = [], None
        while True:
            if cursor:
                body["start_cursor"] = cursor
            res = self.call("POST", f"/data_sources/{data_source_id(GAME_LOG_ENV)}/query", body)
            pages += [parse_page(p) for p in res["results"]]
            if not res.get("has_more"):
                return pages
            cursor = res["next_cursor"]

    def game_titles(self) -> list[str]:
        """Titles of every Game Log entry whose title starts with "Game " (for the next number)."""
        body = {"page_size": 100, "filter": {"property": "Game", "title": {"starts_with": "Game "}}}
        titles, cursor = [], None
        while True:
            if cursor:
                body["start_cursor"] = cursor
            res = self.call("POST", f"/data_sources/{data_source_id(GAME_LOG_ENV)}/query", body)
            titles += [parse_page(p)["title"] for p in res["results"]]
            if not res.get("has_more"):
                return titles
            cursor = res["next_cursor"]

    def pages_with_match_id(self) -> list[dict]:
        """Every Game Log page with a Match ID (for the comp pass)."""
        body = {"page_size": 100, "filter": {"property": "Match ID", "rich_text": {"is_not_empty": True}}}
        pages, cursor = [], None
        while True:
            if cursor:
                body["start_cursor"] = cursor
            res = self.call("POST", f"/data_sources/{data_source_id(GAME_LOG_ENV)}/query", body)
            pages += [parse_page(p) for p in res["results"]]
            if not res.get("has_more"):
                return pages
            cursor = res["next_cursor"]

    def pages_before(self, iso: str) -> list[dict]:
        """Game Log pages dated before `iso`, or undated and created before it."""
        body = {"page_size": 100, "filter": {"or": [
            {"property": "Date", "date": {"before": iso}},
            {"and": [{"property": "Date", "date": {"is_empty": True}},
                     {"timestamp": "created_time", "created_time": {"before": iso}}]}]}}
        pages, cursor = [], None
        while True:
            if cursor:
                body["start_cursor"] = cursor
            res = self.call("POST", f"/data_sources/{data_source_id(GAME_LOG_ENV)}/query", body)
            pages += [{"id": p["id"]} for p in res["results"]]
            if not res.get("has_more"):
                return pages
            cursor = res["next_cursor"]

    def children(self, page_id: str) -> list[dict]:
        out, cursor = [], None
        while True:
            q = f"?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
            res = self.call("GET", f"/blocks/{page_id}/children{q}")
            out += res.get("results", [])
            if not res.get("has_more"):
                return out
            cursor = res["next_cursor"]

    def has_board(self, page_id: str) -> bool:
        res = self.call("GET", f"/blocks/{page_id}/children?page_size=100")
        text = json.dumps(res.get("results", []))
        return "Final board (auto)" in text


def _props(p: dict) -> dict:
    out = {}
    if "title" in p:
        out["Game"] = {"title": [{"text": {"content": p["title"]}}]}
    if "date" in p:
        out["Date"] = {"date": {"start": p["date"] + ":00-03:00"}}
    if "match_id" in p:
        out["Match ID"] = {"rich_text": [{"text": {"content": p["match_id"]}}]}
    if "placement" in p:
        out["Placement"] = {"number": p["placement"]}
    for key, name in (("level", "Level"), ("gold_left", "Gold left"), ("damage", "Damage to players")):
        if p.get(key) is not None:
            out[name] = {"number": p[key]}
    if "comp" in p:
        out["Comp"] = {"relation": [{"id": p["comp"]}] if p["comp"] else []}
    if p.get("comp_match"):
        out["Comp match"] = {"select": {"name": p["comp_match"]}}
    if p.get("last_round"):
        out["Last round"] = {"rich_text": [{"text": {"content": p["last_round"]}}]}
    for key, name in (("queue", "Queue"), ("phase", "Patch"), ("status", "Status"), ("carry", "Main carry"),
                      ("tank", "Main tank"), ("core", "Core synergy"), ("ctype", "Comp type")):
        if p.get(key):
            out[name] = {"select": {"name": p[key]}}
    return out


def _board_blocks(g: dict, note: str) -> list[dict]:
    def para(*runs, color="default"):
        return {"object": "block", "type": "paragraph",
                "paragraph": {"rich_text": list(runs), "color": color}}
    t = lambda s, bold=False: {"type": "text", "text": {"content": s}, "annotations": {"bold": bold}}
    return [para(t(note), color="gray"),
            para(t("Final board (auto):", True), t(" " + g["board"])),
            para(t(f"{g['lobby']} Match ID {g['match_id']}."))]


def _text(block: dict) -> str:
    body = block.get(block.get("type"), {})
    return "".join(r.get("plain_text") or r.get("text", {}).get("content", "") for r in body.get("rich_text", []))


def board_block_ids(blocks: list[dict]) -> list[str]:
    """Ids of the lines this sync wrote: each 'Final board (auto):' paragraph, plus the gray 'lab sync'
    note right before it and the 'Match ID ….' line right after it. Tobsss's own text is never matched."""
    ids = []
    for i, b in enumerate(blocks):
        if b.get("type") != "paragraph" or not _text(b).startswith("Final board (auto):"):
            continue
        if i > 0:
            prev = blocks[i - 1]
            if prev.get("type") == "paragraph" and prev["paragraph"].get("color") == "gray" \
                    and "lab sync" in _text(prev):
                ids.append(prev["id"])
        ids.append(b["id"])
        if i + 1 < len(blocks):
            nxt = blocks[i + 1]
            if nxt.get("type") == "paragraph" and re.search(r"Match ID \S+\.$", _text(nxt)):
                ids.append(nxt["id"])
    return ids


def cleanup(notion, cutoff_ms: int) -> int:
    """Delete (to Notion's trash) the auto board lines on Game Log entries from before cutoff_ms."""
    iso = dt.datetime.fromtimestamp(cutoff_ms / 1000, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    removed = 0
    for page in notion.pages_before(iso):
        for bid in board_block_ids(notion.children(page["id"])):
            notion.call("DELETE", f"/blocks/{bid}")
            removed += 1
    return removed


UUID = re.compile(r"\b[0-9a-f]{8}-?(?:[0-9a-f]{4}-?){3}[0-9a-f]{12}\b", re.I)


def _notion_error(exc: Exception) -> str:
    """Notion's own error message for a failed call. Run logs are public: no headers (token), URLs or page IDs."""
    resp = getattr(exc, "response", None)
    try:
        body = resp.json() if resp is not None else {}
        if resp is not None:
            return UUID.sub("<id>", f"HTTP {resp.status_code}: {body.get('code', '')} {body.get('message', '')}".strip())
    except Exception:
        return f"HTTP {resp.status_code}"
    return UUID.sub("<id>", str(exc)) if isinstance(exc, RuntimeError) else type(exc).__name__


SET_BY_TOBSSS = "set by Tobsss"


def _same_page(a: str | None, b: str | None) -> bool:
    return (a or "").replace("-", "") == (b or "").replace("-", "")


def comp_props(page: dict, game: dict) -> dict:
    """Comp / Comp match changes for one existing page (Workstream A.6):
    - "set by Tobsss" -> never touched;
    - a Comp the lab could not have written (no Comp match yet, "unmatched", or several comps) -> it's his:
      mark it "set by Tobsss";
    - otherwise the lab owns both and writes them when its label changed. Comp type follows the matched comp when
      the page's value is empty or still the lab's own guess. Core synergy is never changed here."""
    if page.get("comp_match") == SET_BY_TOBSSS:
        return {}
    comps, label = page.get("comp_ids") or [], page.get("comp_match")
    if comps and (not label or label == "unmatched" or len(comps) > 1):
        return {"comp_match": SET_BY_TOBSSS}  # a Comp the lab never writes (none next to "unmatched", never two)
    if not game.get("comp_match"):
        return {}
    want = game.get("comp_page_id")
    have = page.get("comp_ids") or []
    same_comp = (not want and not have) or (want and len(have) == 1 and _same_page(have[0], want))
    out = {} if same_comp and page.get("comp_match") == game["comp_match"] else \
        {"comp": want, "comp_match": game["comp_match"]}
    # Comp type follows the matched comp, but only over a value the lab wrote itself (empty or its own guess)
    ctype = game.get("comp_type")
    if ctype and page.get("ctype") != ctype and page.get("ctype") in (None, game.get("ctype")):
        out["ctype"] = ctype
    return out


def comp_pass(notion, games_by_num: dict, write: bool = True) -> tuple[int, int]:
    """Apply comp_props to every Game Log page with a Match ID whose game is still in lab.db (older games too, so a
    newly accepted comp reaches them). Returns (writes attempted, failures)."""
    writes = failed = 0
    for page in notion.pages_with_match_id():
        game = games_by_num.get(mid_num(page["match_id"]))
        if game is None:
            continue
        props = comp_props(page, game)
        if not props:
            continue
        writes += 1
        logging.info("  COMP %s: %s", "UPDATE" if write else "would update", ", ".join(sorted(props)))
        if not write:
            continue
        try:
            notion.call("PATCH", f"/pages/{page['id']}", {"properties": _props(props)})
        except Exception as exc:
            failed += 1
            logging.error("Notion comp update failed for %s: %s", page.get("title") or "a page", _notion_error(exc))
    return writes, failed


def apply(notion: Notion, actions: list[dict], games_by_id: dict) -> int:
    """Apply every action; a failed one is logged with Notion's message and skipped. Returns the failure count."""
    today = dt.datetime.now(TZ).strftime("%b %d")
    failed = 0
    for a in actions:
        try:
            if a["op"] == "create":
                g = a["game"]
                notion.call("POST", "/pages", {
                    "parent": {"type": "data_source_id", "data_source_id": data_source_id(GAME_LOG_ENV)},
                    "properties": _props(a["props"]),
                    "children": _board_blocks(g, f"{today}: created by the lab sync. Add your story, augment "
                                                 "choices and self-assessment, or set Status to log only. "
                                                 "Main carry/tank, Core synergy and Comp type are guesses.")})
            else:
                if a["props"]:
                    notion.call("PATCH", f"/pages/{a['page']}", {"properties": _props(a["props"])})
                if a["board"]:
                    g = games_by_id[a["match_id_for_board"]]
                    notion.call("PATCH", f"/blocks/{a['page']}/children",
                                {"children": _board_blocks(g, f"{today}: synced by the lab sync.")})
        except Exception as exc:  # one bad page must not stop the others
            failed += 1
            what = a["props"].get("title") or "a game"
            logging.error("Notion %s failed for %s: %s", a["op"].upper(), what, _notion_error(exc))
    return failed


def report_failures(failed: int, total: int) -> None:
    """Make failed Notion writes visible on the run page (step summary + warning annotation)."""
    if not failed:
        return
    msg = f"Notion sync: {failed} of {total} actions failed; those games are not synced. See the step log."
    print(f"::warning::{msg}")
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"### ⚠️ {msg}\n")


def _games_by_num(conn: sqlite3.Connection, table: dict, me: set[str]) -> dict:
    """Every stored game of Tobsss's (any age still in lab.db), by Match ID number, for the comp pass."""
    return {mid_num(g["match_id"]): g for g in games_from_db(conn, table, me, 0)}


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="lab.db")
    ap.add_argument("--units", default="units.json")
    ap.add_argument("--me", default="Tobsss#BOIS,Tobsss#PBE")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--patches", default="patches.toml", help="major patches set how long board lines stay")
    ap.add_argument("--write", action="store_true", help="apply the plan (default: dry run)")
    args = ap.parse_args(argv)
    token = os.environ.get("NOTION_TOKEN")
    if not token:
        logging.warning("NOTION_TOKEN not set; Notion sync skipped")
        return 0
    data_source_id(GAME_LOG_ENV)  # fail before any work when it is missing
    table = json.load(open(args.units, encoding="utf-8"))
    since = dt.datetime.now(TZ) - dt.timedelta(days=args.days)
    conn = sqlite3.connect(args.db)
    me = {m.strip().lower() for m in args.me.split(",")}
    games = games_from_db(conn, table, me, int(since.timestamp() * 1000))
    notion = Notion(token)
    pages = notion.recent_pages(since.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    for p in pages:
        p["has_board"] = notion.has_board(p["id"])
    actions = plan(games, pages)
    number_titles(actions, highest_game_number(notion.game_titles()) + 1)
    # remember which game each update belongs to (for the board text)
    by_page = {}
    pool = list(pages)
    for g in sorted(games, key=lambda g: g["time"]):
        p = _match(g, pool)
        if p:
            pool.remove(p)
            by_page[p["id"]] = g["match_id"]
    for a in actions:
        if a["op"] == "update":
            a["match_id_for_board"] = by_page[a["page"]]
    logging.info("Notion sync: %s games in the last %s days, %s Game Log pages, %s actions",
                 len(games), args.days, len(pages), len(actions))
    for a in actions:
        if a["op"] == "create":
            logging.info("  CREATE %s", a["props"]["title"])
        else:
            logging.info("  UPDATE a page: %s%s", ", ".join(sorted(a["props"])) or "-", " + final board" if a["board"] else "")
    if args.write:
        failed = apply(notion, actions, {g["match_id"]: g for g in games})
        comp_writes, comp_failed = comp_pass(notion, _games_by_num(conn, table, me))
        failed += comp_failed
        report_failures(failed, len(actions) + comp_writes)
        logging.info("Notion sync: applied (%s failed); comp pass: %s pages updated, %s failed",
                     failed, comp_writes, comp_failed)
        cutoff = db.retention_cutoff(lines.load_patches(args.patches, major_only=True), int(time.time() * 1000))
        logging.info("Notion sync: removed %s auto board lines from entries before the previous major patch",
                     cleanup(notion, cutoff))
        return 1 if failed else 0
    comp_writes, _ = comp_pass(notion, _games_by_num(conn, table, me), write=False)
    logging.info("Notion sync: dry run (nothing written); comp pass would update %s pages", comp_writes)
    return 0


def cli() -> int:
    """main(), with a failed Notion read reported as one redacted line instead of a traceback (it holds page URLs)."""
    try:
        return main()
    except Exception as exc:
        msg = f"Notion sync stopped: {_notion_error(exc)}"
        logging.error(msg)
        print(f"::warning::{msg}")
        return 1


if __name__ == "__main__":
    raise SystemExit(cli())
