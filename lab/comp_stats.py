"""Comp stats (game hub plan, Phase 2): per accepted comp, patch and window, how the followed top climbers
and Tobsss do on it, written to the Notion "Comp stats" database after the comp matcher has run.

- Patch = the latest major patch that has started (patches.toml); its b patches count with it.
- Windows: "first 72h" from the patch start, "last 7 days", "whole patch".
- Counted boards: comp_match exact or likely. Climbers = matches.source 'climber'; Tobsss = his Riot IDs.
- One Notion row per comp x patch x window, matched by Name ("<comp> · <patch> · <window>"). Rows of this patch
  that no longer have games are set to 0 / empty, never deleted. Older patches' rows stay as history.
- Notion gets aggregates only. Run logs are public: counts only, no comp names, Riot IDs or page IDs.
"""
import argparse
import datetime as dt
import json
import logging
import os
import sqlite3
import tomllib
from collections import Counter

from lab import catalog, db
from lab.notion_sync import _notion_error, data_source_id

STATS_ENV = "NOTION_COMP_STATS_ID"  # the Comp stats DB's data source ID (a repository secret, never in code)
H = 3_600_000
COUNTED = ("exact", "likely")
WINDOWS = ("first 72h", "last 7 days", "whole patch")


def current_major(patches_path: str, now_ms: int) -> tuple[str, int]:
    """(name, start ms) of the latest major patch that has started."""
    with open(patches_path, "rb") as f:
        data = tomllib.load(f)
    started = []
    for p in data.get("patch", []):
        if not p.get("major"):
            continue
        ms = int(dt.datetime.fromisoformat(p["start"].replace("Z", "+00:00")).timestamp() * 1000)
        if ms <= now_ms:
            started.append((ms, p["name"]))
    if not started:
        raise ValueError("no major patch has started")
    ms, name = max(started)
    return name, ms


def windows(start_ms: int, now_ms: int) -> dict[str, tuple[int, int]]:
    return {"first 72h": (start_ms, start_ms + 72 * H),
            "last 7 days": (now_ms - 7 * 24 * H, now_ms),
            "whole patch": (start_ms, now_ms)}


def load_boards(conn: sqlite3.Connection, me: set[str]) -> list[dict]:
    """Tobsss's own boards ('me') and followed climbers' boards ('climber'); lobby mates are left out."""
    out = []
    for mid, puuid, riot_id, ms, place, comp, match, variant, source in conn.execute(
            "SELECT match_id, puuid, riot_id, game_datetime, placement, comp_page_id, comp_match, comp_variant, source"
            " FROM matches"):
        if source == "climber":
            group = "climber"
        elif (riot_id or "").lower() in me:
            group = "me"
        else:
            continue
        out.append({"group": group, "ms": ms, "placement": place, "comp": comp, "match": match,
                    "variant": variant, "puuid": puuid})
    return out


def _stats(boards: list[dict]) -> dict:
    n = len(boards)
    if not n:
        return {"games": 0, "players": 0, "avg": None, "top4": None, "win": None}
    places = [x["placement"] for x in boards]
    return {"games": n, "players": len({x["puuid"] for x in boards}),
            "avg": round(sum(places) / n, 2),
            "top4": round(100 * sum(p <= 4 for p in places) / n, 1),
            "win": round(100 * sum(p == 1 for p in places) / n, 1)}


def _variants(boards: list[dict]) -> str:
    if not boards:
        return ""
    counts = Counter(x["variant"] or "main" for x in boards)
    order = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return " · ".join(f"{label} {round(100 * n / len(boards))}%" for label, n in order)


def compute_rows(boards: list[dict], comps: dict, patch: str, start_ms: int, now_ms: int,
                 wins: dict | None = None) -> list[dict]:
    """One row per comp x window that has at least one counted game (climbers or Tobsss).
    `wins` = {name: (lo, hi)}; the Notion Comp stats windows by default."""
    rows = []
    for window, (lo, hi) in (wins or windows(start_ms, now_ms)).items():
        lo = max(lo, start_ms)  # never reach into the previous patch
        inside = [x for x in boards if lo <= x["ms"] < hi + 1 and x["match"] in COUNTED and x["comp"] in comps]
        for comp_id in sorted({x["comp"] for x in inside}):
            mine = [x for x in inside if x["comp"] == comp_id and x["group"] == "me"]
            theirs = [x for x in inside if x["comp"] == comp_id and x["group"] == "climber"]
            c, m = _stats(theirs), _stats(mine)
            rows.append({"name": f"{comps[comp_id].name} · {patch} · {window}", "comp": comp_id, "patch": patch,
                         "window": window, "climber_games": c["games"], "climber_players": c["players"],
                         "climber_avg": c["avg"], "climber_top4": c["top4"], "climber_win": c["win"],
                         "climber_variants": _variants(theirs), "my_games": m["games"], "my_avg": m["avg"],
                         "my_top4": m["top4"], "my_win": m["win"]})
    return rows


def _num(v):
    return {"number": v}


def _props(r: dict, updated: str) -> dict:
    return {"Name": {"title": [{"text": {"content": r["name"]}}]},
            "Comp": {"relation": [{"id": r["comp"]}]},
            "Patch": {"select": {"name": r["patch"]}},
            "Window": {"select": {"name": r["window"]}},
            "Climber games": _num(r["climber_games"]), "Climber players": _num(r["climber_players"]),
            "Climber avg": _num(r["climber_avg"]), "Climber top-4 %": _num(r["climber_top4"]),
            "Climber win %": _num(r["climber_win"]),
            "Climber variants": {"rich_text": [{"text": {"content": r["climber_variants"]}}] if r["climber_variants"] else []},
            "My games": _num(r["my_games"]), "My avg": _num(r["my_avg"]), "My top-4 %": _num(r["my_top4"]),
            "Updated": {"date": {"start": updated}}}


ZERO = {"Climber games": _num(0), "Climber players": _num(0), "Climber avg": _num(None),
        "Climber top-4 %": _num(None), "Climber win %": _num(None), "Climber variants": {"rich_text": []},
        "My games": _num(0), "My avg": _num(None), "My top-4 %": _num(None)}


def _existing(notion, ds: str, patch: str) -> dict[str, str]:
    body = {"page_size": 100, "filter": {"property": "Patch", "select": {"equals": patch}}}
    out, cursor = {}, None
    while True:
        if cursor:
            body["start_cursor"] = cursor
        res = notion.call("POST", f"/data_sources/{ds}/query", body)
        for p in res["results"]:
            title = "".join(t.get("plain_text", "") for t in p["properties"]["Name"]["title"])
            out[title] = p["id"]
        if not res.get("has_more"):
            return out
        cursor = res["next_cursor"]


def sync(notion, rows: list[dict], patch: str, updated: str) -> tuple[int, int, int, int]:
    """Upsert rows by Name; this patch's rows with no games left are zeroed. Returns (created, updated, zeroed, failed)."""
    ds = data_source_id(STATS_ENV)
    have = _existing(notion, ds, patch)
    created = updated_n = zeroed = failed = 0
    names = {r["name"] for r in rows}
    for r in rows:
        try:
            if r["name"] in have:
                notion.call("PATCH", f"/pages/{have[r['name']]}", {"properties": _props(r, updated)})
                updated_n += 1
            else:
                notion.call("POST", "/pages", {"parent": {"type": "data_source_id", "data_source_id": ds},
                                               "properties": _props(r, updated)})
                created += 1
        except Exception as exc:
            failed += 1
            logging.error("Comp stats: a row write failed: %s", type(exc).__name__)
    for name, pid in have.items():
        if name in names:
            continue
        try:
            notion.call("PATCH", f"/pages/{pid}", {"properties": {**ZERO, "Updated": {"date": {"start": updated}}}})
            zeroed += 1
        except Exception as exc:
            failed += 1
            logging.error("Comp stats: zeroing a stale row failed: %s", type(exc).__name__)
    return created, updated_n, zeroed, failed


def _summary(lines: list[str]) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path and lines:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description="Write per-comp stats (climbers vs Tobsss) to the Notion Comp stats DB")
    ap.add_argument("--db", default="lab.db")
    ap.add_argument("--units", default="units.json")
    ap.add_argument("--patches", default="patches.toml")
    ap.add_argument("--me", default="Tobsss#BOIS")
    args = ap.parse_args(argv)
    token = os.environ.get("NOTION_TOKEN")
    if not token or not os.environ.get(STATS_ENV):
        logging.warning("NOTION_TOKEN or %s not set; comp stats skipped", STATS_ENV)
        return 0
    from lab.notion_sync import Notion
    notion = Notion(token)
    table = json.load(open(args.units, encoding="utf-8"))
    known = {u["name"] for u in table["units"].values()}
    try:
        comps = {c.page_id: c for c in catalog.load_catalog(notion, known)}
    except catalog.CatalogUnavailable as exc:
        msg = f"Comp stats skipped: comp catalog unavailable ({exc})"
        logging.warning(msg)
        print(f"::warning::{msg}")
        _summary([f"### ⚠️ {msg}"])
        return 1
    now = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    patch, start = current_major(args.patches, now)
    conn = db.connect(args.db)
    boards = [x for x in load_boards(conn, {m.strip().lower() for m in args.me.split(",")}) if x["ms"] >= start]
    rows = compute_rows(boards, comps, patch, start, now)
    updated = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        created, upd, zeroed, failed = sync(notion, rows, patch, updated)
    except Exception as exc:
        msg = f"Comp stats: Notion unavailable ({_notion_error(exc)})"
        logging.error(msg)
        print(f"::warning::{msg}")
        _summary([f"### ⚠️ {msg}"])
        return 1
    labels = {g: Counter(x["match"] or "no label" for x in boards if x["group"] == g) for g in ("climber", "me")}

    def share(c: Counter) -> str:
        total = sum(c.values())
        counted = sum(c[k] for k in COUNTED)
        return f"{counted} of {total} boards matched" + (f" ({round(100 * (total - counted) / total)}% not counted)"
                                                         if total else "")
    line = (f"Comp stats ({patch}): {len(rows)} rows; created {created}, updated {upd}, zeroed {zeroed}, "
            f"failed {failed}. Climbers: {share(labels['climber'])}. Tobsss: {share(labels['me'])}.")
    logging.info(line)
    _summary([line])
    if failed:
        print(f"::warning::Comp stats: {failed} Notion writes failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
