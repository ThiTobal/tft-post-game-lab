"""Player pages (Stage 2): one private static page per player, rebuilt each run and deployed to Cloudflare Pages.

Each page shows, for the current major patch, how the followed top climbers do on every accepted comp next to
that player's own games (the "Try more" view). Cloudflare Access protects each /p/<slug>/ path by email; a small
_worker.js sends every other host (the *.pages.dev addresses) to the protected domain, so the login can't be skipped.

Pages never carry boards, PUUIDs, Riot IDs, catalog signatures or Notion IDs: only comp names and aggregates.
Testers are listed in the PAGES_TESTERS secret (JSON), never in this public repository. Logs print counts only.
"""
import argparse
import datetime as dt
import html
import json
import logging
import os
import re
from dataclasses import dataclass

from lab import catalog, db, lab_score
from lab.comp_stats import COUNTED, compute_rows, current_major

DEFAULT_HOST = "lab.tobsss-lab.com"
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
DISCLAIMER = ("This page isn't endorsed by Riot Games and doesn't reflect the views or opinions of Riot Games or anyone "
              "officially involved in producing or managing Riot Games properties. Riot Games, and all associated "
              "properties are trademarks or registered trademarks of Riot Games, Inc.")


PLATFORMS = {"br1", "na1", "la1", "la2", "euw1", "eun1", "tr1", "ru", "kr", "jp1", "oc1", "sg2", "tw2", "vn2", "me1"}


@dataclass(frozen=True)
class Player:
    slug: str
    label: str
    riot_ids: tuple
    platform: str = "br1"


def players_from_env() -> list[Player]:
    """Tobsss first, then the testers from the PAGES_TESTERS secret (bad entries are skipped)."""
    out = [Player("tobsss", "Tobsss", ("Tobsss#BOIS",), "br1")]
    raw = os.environ.get("PAGES_TESTERS", "").strip()
    if not raw:
        return out
    try:
        items = json.loads(raw)
    except json.JSONDecodeError:
        logging.warning("PAGES_TESTERS is not valid JSON; testers skipped")
        return out
    skipped = 0
    for it in items if isinstance(items, list) else []:
        slug, label, ids = it.get("slug", ""), it.get("label", ""), it.get("riot_ids") or []
        platform = str(it.get("platform", "br1")).lower()
        if (not (isinstance(slug, str) and SLUG.match(slug) and label and ids) or slug in {p.slug for p in out}
                or platform not in PLATFORMS or not all("#" in str(i) for i in ids)):
            skipped += 1
            continue
        out.append(Player(slug, str(label), tuple(str(i) for i in ids), platform))
    if skipped:
        logging.warning("PAGES_TESTERS: %s entries skipped (slug: lowercase letters, digits, dashes)", skipped)
    return out


def load_boards(conn, players: list[Player]) -> list[dict]:
    """Climbers' boards plus the boards of every listed player (by Riot ID); other lobby boards are left out."""
    ids = {i.lower() for p in players for i in p.riot_ids}
    out = []
    for puuid, riot_id, ms, place, comp, match, variant, source, platform in conn.execute(
            "SELECT puuid, riot_id, game_datetime, placement, comp_page_id, comp_match, comp_variant, source, platform"
            " FROM matches"):
        if source != "climber" and (riot_id or "").lower() not in ids:
            continue
        out.append({"climber": source == "climber", "ms": ms, "placement": place, "comp": comp, "match": match,
                    "variant": variant, "puuid": puuid, "riot_id": riot_id or "", "platform": (platform or "").lower()})
    return out


def split_for_player(boards: list[dict], player: Player) -> list[dict]:
    """Every climber board (group 'climber') plus this player's own boards (group 'me'). A player who is also a top
    climber has those boards in both groups: they belong to the baseline and to the player."""
    mine = {i.lower() for i in player.riot_ids}
    out = []
    for b in boards:
        if (b.get("riot_id") or "").lower() in mine:
            out.append({**b, "group": "me"})
        if b.get("climber"):
            out.append({**b, "group": "climber"})
    return out


H = 3_600_000


def page_windows(start_ms: int, now_ms: int) -> dict:
    """The page's own windows (Tobsss, Dec 31); the Notion Comp stats keep theirs."""
    return {"whole patch": (start_ms, now_ms), "last 5 days": (now_ms - 120 * H, now_ms),
            "last 3 days": (now_ms - 72 * H, now_ms), "last 24h": (now_ms - 24 * H, now_ms)}


def player_rows(boards: list[dict], comps: dict, patch: str, start_ms: int, now_ms: int) -> list[dict]:
    """Compact rows for the page: comp name and aggregates only."""
    out = []
    wins = page_windows(start_ms, now_ms)
    for r in compute_rows(boards, comps, patch, start_ms, now_ms, wins):
        lo, hi = wins[r["window"]]
        lo = max(lo, start_ms)
        out.append({"comp": r["name"].split(" · ")[0], "window": r["window"], "cg": r["climber_games"],
                    "cp": r["climber_players"], "cavg": r["climber_avg"], "ctop4": r["climber_top4"],
                    "cwin": r["climber_win"], "lines": r["climber_variants"], "mg": r["my_games"],
                    "mavg": r["my_avg"], "mtop4": r["my_top4"], "mwin": r["my_win"],
                    "reg": _by_server(boards, r["comp"], lo, hi)})
    return out


def _by_server(boards: list[dict], comp: str, lo: int, hi: int) -> dict:
    """Climber sums per server for one comp and window: [games, players, placement sum, top 4s, wins, variants]."""
    acc = {}
    for b in boards:
        if b.get("group") != "climber" or b["comp"] != comp or b["match"] not in COUNTED or not lo <= b["ms"] < hi + 1:
            continue
        a = acc.setdefault(b.get("platform") or "other", [0, set(), 0, 0, 0, {}])
        a[0] += 1; a[1].add(b["puuid"]); a[2] += b["placement"]; a[3] += b["placement"] <= 4; a[4] += b["placement"] == 1
        v = b.get("variant") or "main"
        a[5][v] = a[5].get(v, 0) + 1
    return {k: [a[0], len(a[1]), a[2], a[3], a[4], a[5]] for k, a in sorted(acc.items())}


def set_stats(my_boards: list[dict], totals: list[tuple], comps: dict, patch: str, set_start_ms: int,
              now_ms: int) -> dict:
    """Per comp, the player's whole-set record: stored boards since the set started plus the totals rolled up from
    pruned patches of the same set. sg/savg/stop4 = games, average, top-4 %; r7 = games in the last 7 days."""
    prefix = patch.split(".")[0] + "."
    acc = {}
    for b in my_boards:
        if b.get("group") == "me" and b["match"] in COUNTED and b["comp"] in comps and b["ms"] >= set_start_ms:
            a = acc.setdefault(b["comp"], [0, 0, 0, 0, 0])
            a[0] += 1; a[1] += b["placement"]; a[2] += b["placement"] <= 4; a[3] += b["ms"] >= now_ms - 7 * 24 * 3_600_000
            a[4] += b["placement"] == 1
    for _rid, p, comp, games, place_sum, top4, wins in totals:
        if p.startswith(prefix) and comp in comps:
            a = acc.setdefault(comp, [0, 0, 0, 0, 0])
            a[0] += games; a[1] += place_sum; a[2] += top4; a[4] += wins
    return {comps[c].name: {"sg": g, "savg": round(ps / g, 2), "stop4": round(100 * t4 / g, 1),
                            "swin": round(100 * w / g, 1), "r7": r7}
            for c, (g, ps, t4, r7, w) in acc.items() if g}


GUIDE_HOSTS = {"tftacademy.com": "TFT Academy", "tftflow.com": "TFT Flow", "tftlab.com.br": "TFTLab",
               "tftable.cc": "TFTable", "metatft.com": "MetaTFT", "tft-coaching.com": "TFT Coaching",
               "tftpremium.com": "TFT Premium"}


def _guide(url):
    """A public guide link from a known TFT site, or None (anything else never reaches a page)."""
    from urllib.parse import urlparse
    if not url:
        return None
    u = urlparse(url)
    host = (u.hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    if u.scheme != "https" or host not in GUIDE_HOSTS:
        return None
    return {"site": GUIDE_HOSTS[host], "url": url}


def comp_info(comps: dict, units_table: dict) -> dict:
    """What a tester sees when opening a comp: its type, the MAIN board only (by cost; carries = starred units),
    the traits those units activate (no emblems), the sites that list it and one public guide link.
    Variant lines, weights and match thresholds never reach a page."""
    by_name = {u["name"]: u for u in units_table.get("units", {}).values()}
    bps = units_table.get("traits", {})
    out = {}
    for c in comps.values():
        main = next((s for s in c.signatures if s.label == "main"), c.signatures[0] if c.signatures else None)
        if main is None:
            continue
        units = sorted(({"n": n, "c": by_name.get(n, {}).get("cost", 0), "k": int(n in main.keys)} for n in main.units),
                       key=lambda u: (u["c"], u["n"]))
        count = {}
        for n in main.units:
            for t in by_name.get(n, {}).get("traits", []):
                count[t] = count.get(t, 0) + 1
        emblems = [e for e in c.emblems if e in bps]
        for e in emblems:
            count[e] = count.get(e, 0) + 1
        traits = []
        for t, k in count.items():
            b = (bps.get(t) or {}).get("breakpoints") or []
            if b and b[0] >= 2 and k >= b[0]:
                traits.append([k, t])
        traits.sort(key=lambda x: (-x[0], x[1]))
        links = c.guide_urls or ((c.guide_url,) if c.guide_url else ())
        guides, seen = [], set()
        for g in (_guide(u) for u in links):
            if g and g["url"] not in seen:
                seen.add(g["url"]); guides.append(g)
        out[c.name] = {"type": c.type_label, "units": units, "emblems": emblems, "traits": traits,
                       "sites": list(c.listed_by), "guides": guides, "sit": c.situational}
    return out


def _json_for_script(obj) -> str:
    """JSON that is safe inside a <script> element (no raw <, >, & or line separators)."""
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return (s.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


TEMPLATE_DIR = os.path.join(os.path.dirname(__file__), "templates")
with open(os.path.join(TEMPLATE_DIR, "player.html"), encoding="utf-8") as _f:
    PAGE = _f.read()  # the player page (design: Claude Design canvas "Player page redesign", artboard D)

SERVER_ORDER = ["br1", "na1", "euw1", "eun1", "kr", "jp1"]


LANDING = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="robots" content="noindex, nofollow">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Private</title>
<style>body{font:15px system-ui,sans-serif;margin:15vh auto;max-width:32em;padding:0 18px;color:#555}</style></head>
<body><p>These pages are private. If you were invited, open the link you were sent.</p></body></html>
"""

WORKER = """// Only the protected domain serves the pages; Cloudflare Access sits in front of it.
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.hostname !== "__HOST__") {
      url.hostname = "__HOST__"; url.protocol = "https:"; url.port = "";
      return Response.redirect(url.toString(), 301);
    }
    return env.ASSETS.fetch(request);
  }
};
"""


def render_page(player: Player, rows: list[dict], patch: str, updated: str, mine: dict | None = None,
                info: dict | None = None, regs: list | None = None, rk: dict | None = None) -> str:
    title = html.escape(f"{player.label} · Tobsss Lab")
    data = _json_for_script({"player": player.label, "patch": patch, "updated": updated, "rows": rows,
                             "mine": mine or {}, "info": info or {}, "regs": regs or [],
                             "rk": rk or {"names": [], "order": {}}})
    return (PAGE.replace("__TITLE__", title).replace("__DISCLAIMER__", html.escape(DISCLAIMER, quote=False))
            .replace("__DATA__", data))


def build_site(boards, players, comps, patch, start_ms, now_ms, updated, out_dir, host=DEFAULT_HOST,
               totals: dict | None = None, set_start_ms: int | None = None, units: dict | None = None) -> int:
    """Write the whole site to out_dir. Returns the number of player pages written."""
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(LANDING)
    with open(os.path.join(out_dir, "robots.txt"), "w", encoding="utf-8") as f:
        f.write("User-agent: *\nDisallow: /\n")
    with open(os.path.join(out_dir, "_worker.js"), "w", encoding="utf-8") as f:
        f.write(WORKER.replace("__HOST__", host))
    info = comp_info(comps, units or {})
    present = {b.get("platform") for b in boards if b.get("climber") and b.get("platform")}
    regs = [r for r in SERVER_ORDER if r in present] + sorted(present - set(SERVER_ORDER))
    built = []
    for p in players:
        mine_boards = split_for_player(boards, p)
        rows = player_rows(mine_boards, comps, patch, start_ms, now_ms)
        mine = set_stats(mine_boards, (totals or {}).get(p.slug, []), comps, patch,
                         start_ms if set_start_ms is None else set_start_ms, now_ms)
        built.append((p, rows, mine))
    rk = lab_score.ranks([r for _, rows, _ in built for r in rows], regs,  # climber-only: the same for everyone
                         lab_score.weights_from_env())
    for p, rows, mine in built:
        folder = os.path.join(out_dir, "p", p.slug)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "index.html"), "w", encoding="utf-8") as f:
            f.write(render_page(p, rows, patch, updated, mine, info, regs, rk))
    return len(built)


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description="Build the private player pages (static site) from lab.db")
    ap.add_argument("--db", default="lab.db")
    ap.add_argument("--units", default="units.json")
    ap.add_argument("--patches", default="patches.toml")
    ap.add_argument("--out", default="site")
    ap.add_argument("--host", default=DEFAULT_HOST)
    args = ap.parse_args(argv)
    token = os.environ.get("NOTION_TOKEN")
    if not token:
        logging.warning("NOTION_TOKEN not set; player pages skipped (comp names come from the catalog)")
        return 1
    from lab.notion_sync import Notion
    table = json.load(open(args.units, encoding="utf-8"))
    known = {u["name"] for u in table["units"].values()}
    try:
        comps = {c.page_id: c for c in catalog.load_catalog(Notion(token), known)}
    except catalog.CatalogUnavailable as exc:
        logging.warning("Player pages skipped: comp catalog unavailable (%s)", type(exc).__name__)
        return 1
    now = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    patch, start = current_major(args.patches, now)
    players = players_from_env()
    from lab import lines
    prefix = patch.split(".")[0] + "."
    set_start = min((ms for ms, name in lines.load_majors(args.patches) if name.startswith(prefix)), default=start)
    conn = db.connect(args.db)
    boards = load_boards(conn, players)  # climber rows are clipped to the patch; the player's own go back to set start
    totals = {p.slug: db.player_totals(conn, {i.lower() for i in p.riot_ids}) for p in players}
    updated = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    n = build_site(boards, players, comps, patch, start, now, updated, args.out, host=args.host,
                   totals=totals, set_start_ms=set_start, units=table)
    counted = sum(1 for b in boards if b["match"] in COUNTED and b["ms"] >= start)
    logging.info("Player pages (%s): %s pages built from %s counted boards", patch, n, counted)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
