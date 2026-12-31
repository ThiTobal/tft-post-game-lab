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

from lab import catalog, db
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
                       "sites": list(c.listed_by), "guides": guides}
    return out


def _json_for_script(obj) -> str:
    """JSON that is safe inside a <script> element (no raw <, >, & or line separators)."""
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    return (s.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>__TITLE__</title>
<style>
:root{--bg:#14161a;--panel:#1c1f25;--line:#2c3038;--fg:#e8e9ec;--muted:#9aa0aa;--good:#5fc48a;--warn:#e0a84a;--accent:#7aa7ff;color-scheme:dark}
:root[data-theme=light]{--bg:#f6f7f9;--panel:#fff;--line:#e2e4e8;--fg:#1d2026;--muted:#646b76;--good:#1e8a4c;--warn:#a86a00;--accent:#2f5fd0;color-scheme:light}
@media (prefers-color-scheme: light){:root:not([data-theme=dark]){--bg:#f6f7f9;--panel:#fff;--line:#e2e4e8;--fg:#1d2026;--muted:#646b76;--good:#1e8a4c;--warn:#a86a00;--accent:#2f5fd0;color-scheme:light}}
.tools{display:flex;gap:8px;align-items:center}
.theme{all:unset;cursor:pointer;padding:3px 10px;border:1px solid var(--line);border-radius:6px;font-size:13px;color:var(--muted)}.theme:focus-visible{outline:2px solid var(--accent)}
.filters{background:var(--panel);border:1px solid var(--line);border-radius:10px;margin:14px 0}
.fgroup{padding:10px 16px}.fgroup+.fgroup{border-top:1px solid var(--line)}
.fgroup h2{font-size:12px;letter-spacing:.04em;text-transform:uppercase;color:var(--muted);margin:0 0 2px;font-weight:600}
.fgroup .controls{margin:6px 0}
.help{margin:4px 0 0}.help summary{cursor:pointer;color:var(--accent);font-size:14px;width:max-content}
.helpbody{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:4px 16px;margin-top:8px;font-size:14px;color:var(--muted);max-width:62em}
.warn{color:var(--warn);font-size:13px;margin:0 0 10px}
.servers{border:0;margin:0;padding:0;display:flex;align-items:center;gap:6px;flex-wrap:wrap;color:var(--muted);font-size:14px}
.servers legend{float:left;margin-right:4px;padding:0}
.servers label{display:inline-flex;align-items:center;gap:4px;padding:3px 8px;border:1px solid var(--line);border-radius:999px;cursor:pointer;color:var(--fg);font-size:13px}
.servers input{accent-color:var(--accent);margin:0}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:1080px;margin:0 auto;padding:28px 18px 40px}
.top{display:flex;justify-content:space-between;align-items:center;gap:12px}
.lang button{all:unset;cursor:pointer;padding:3px 9px;border:1px solid var(--line);font-size:13px;color:var(--muted)}
.lang button:first-child{border-radius:6px 0 0 6px}.lang button:last-child{border-radius:0 6px 6px 0}
.lang button[aria-pressed=true]{color:var(--fg);background:var(--panel);font-weight:600}.lang button:focus-visible{outline:2px solid var(--accent)}
h1{font-size:26px;font-weight:600;margin:0}.sub{color:var(--muted);margin:6px 0 18px;max-width:62em}
.controls{display:flex;flex-wrap:wrap;gap:10px 22px;align-items:center;margin:14px 0}
label{color:var(--muted);font-size:14px}select{margin-left:6px;background:var(--panel);color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:5px 8px;font:inherit}
.wrap{overflow-x:auto;background:var(--panel);border:1px solid var(--line);border-radius:10px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:8px 12px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th{font-size:12px;color:var(--muted);font-weight:600;white-space:normal;vertical-align:bottom}th.grp{text-align:center;border-bottom:none;padding-bottom:0}
td:first-child,th:first-child{text-align:left}td.lines{color:var(--muted);font-size:13px;text-align:left;white-space:normal;min-width:8em;max-width:13em}td.cg{white-space:normal}.pl{display:block;color:var(--muted);font-size:12px}
tr.thin td{color:var(--muted)}tr.try td:first-child{font-weight:600}
.badge{display:inline-block;margin-left:8px;padding:1px 7px;border-radius:9px;font-size:11px;border:1px solid currentColor}
button.comp{all:unset;cursor:pointer;border-bottom:1px dotted var(--muted)}button.comp:focus-visible{outline:2px solid var(--accent)}
tr.info td{background:var(--bg);text-align:left;white-space:normal;padding:12px 16px}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0}.chip{padding:2px 8px;border-radius:6px;border:1px solid;font-size:13px}
.chip.k{font-weight:700}.c1{color:#9aa0aa}.c2{color:#5fc48a}.c3{color:#4ea1ff}.c4{color:#c07cff}.c5{color:#e8a93a}
.meta{color:var(--muted);font-size:13px;margin:4px 0}.meta a{color:var(--accent)}
.b1{color:var(--good)}.b2{color:var(--warn)}.b3{color:var(--muted)}
.note{color:var(--muted);font-size:13px;margin:12px 0 0}.empty{padding:18px;color:var(--muted)}
footer{color:var(--muted);font-size:12px;margin-top:28px;max-width:62em}
</style></head><body><main>
<div class="top"><h1>__TITLE__</h1><div class="tools"><button type="button" class="theme" id="theme"></button><div class="lang" role="group" aria-label="Language"><button type="button" data-lang="en">EN</button><button type="button" data-lang="pt">PT</button></div></div></div>
<p class="sub"><span data-t="patch"></span> <b id="patch"></b> · <span data-t="updated"></span> <span id="updated"></span>. <span data-t="intro"></span></p>
<details class="help"><summary data-t="howTo"></summary><div class="helpbody">
<p data-t="clickNote"></p><p data-th="badgeNote"></p><p data-t="windowNote"></p></div></details>
<section class="filters" aria-label="Filters">
<div class="fgroup"><h2 data-t="climberFilters"></h2><div class="controls">
<label><span data-t="window"></span><select id="win"><option value="whole patch" data-t="wholePatch"></option><option value="last 5 days" data-t="last5"></option><option value="last 3 days" data-t="last3"></option><option value="last 24h" data-t="last24"></option></select></label>
<fieldset class="servers" id="servers"><legend data-t="servers"></legend></fieldset>
<label><span data-t="rankBy"></span><select id="rank"><option value="win" data-t="rankWin"></option><option value="top4" data-t="rankTop4"></option><option value="avg" data-t="rankAvg"></option></select></label>
</div></div>
<div class="fgroup"><h2 data-t="yourFilters"></h2><div class="controls">
<label><span data-t="yourGames"></span><select id="you"><option value="patch" data-t="thisPatch"></option><option value="set" data-t="wholeSet"></option></select></label>
<label><span data-t="show"></span><select id="show"><option value="all" data-t="showAll"></option><option value="badged" data-t="showBadged"></option><option value="few" data-t="showFew"></option></select></label>
</div></div>
</section>
<p class="warn" id="small" hidden data-t="smallSample"></p>
<div class="wrap"><table><thead>
<tr><th></th><th class="grp" colspan="5" data-t="climbers"></th><th class="grp" colspan="4" id="youhead"></th></tr>
<tr><th data-t="comp"></th><th data-t="games"></th><th data-t="winPct"></th><th data-t="avgPlace"></th><th data-t="top4"></th><th style="text-align:left" data-t="lines"></th><th data-t="games"></th><th data-t="winPct"></th><th data-t="avgPlace"></th><th data-t="top4"></th></tr>
</thead><tbody id="rows"></tbody></table></div>
<footer>__DISCLAIMER__</footer>
</main>
<script type="application/json" id="data">__DATA__</script>
<script>
(function(){
var D=JSON.parse(document.getElementById('data').textContent);
var T={
 en:{patch:'Patch',updated:'updated',intro:'How the top climbers (the 25 who gained the most LP in Master+ over the last 3 days, per server) do on each meta comp, next to your own games. Climbers average better than 4.5 on almost everything, so compare comps with each other. Rows with fewer than 20 climber games are faded and listed last.',
  window:'Window of data',wholePatch:'Entire patch',last5:'Last 5 days',last3:'Last 3 days',last24:'Last 24 h',rankBy:'Rank by',rankWin:'Climber win rate',rankTop4:'Climber top 4 rate',rankAvg:'Climber average placement',climberFilters:'Top climbers',yourFilters:'Your games',servers:'Servers',howTo:'How to read this page',windowNote:'Windows count climber games from the start of the patch (Entire patch) or from the last 5 days, 3 days or 24 hours. Your own columns follow "Games from".',smallSample:'Last 24 h has few climber games: most comps fall under 20 games and are faded. Read it as a hint, not a trend.',lightMode:'☀ Light',darkMode:'☾ Dark',
  yourGames:'Games from',thisPatch:'This patch',wholeSet:'Whole set',show:'Show',showAll:'All comps',showBadged:'Badged comps only',showFew:"Comps I've played 2 times or fewer",
  climbers:'Top climbers',youPatch:'You · this patch',youSet:'You · whole set',comp:'Comp',games:'Games',winPct:'Win %',avgPlace:'Avg place',top4:'Top 4 %',lines:'Lines played',players:'players',
  clickNote:'Click a comp to see its board: carries (the units that hold items) are marked ★, colours show unit cost.',
  badgeNote:'Badges go only on comps that are doing well for climbers (20+ games and in the top third by the ranking you picked), in priority order: <span class="badge b1">Learn</span> you’ve played it 2 times or fewer this set · <span class="badge b2">Revisit</span> you know it (3+ games this set) but haven’t played it in the last 7 days · <span class="badge b3">In rotation</span> you played it in the last 7 days. Only finished games; nothing live.',
  learn:'Learn',revisit:'Revisit',rotation:'In rotation',empty72:'No climber games in this window yet.',emptyAny:'No games for this window yet.',
  noBoard:'No board on file for this comp.',star:'★ = the most important units of this comp: they hold the items.',traits:'Traits from these units: ',traitsEmblem:'Traits with the emblem: ',
  emblem:function(t){return t+' emblem'},listed:'Listed by ',guide:'Guide: ',guides:'Guides: '},
 pt:{patch:'Patch',updated:'atualizado em',intro:'Como os top climbers (os 25 que mais ganharam PDL no Mestre+ nos últimos 3 dias, por servidor) se saem em cada comp do meta, ao lado dos seus jogos. Os climbers têm média melhor que 4,5 em quase tudo, então compare as comps entre si. Linhas com menos de 20 jogos de climbers ficam apagadas e vão para o fim.',
  window:'Janela de dados',wholePatch:'Patch inteiro',last5:'Últimos 5 dias',last3:'Últimos 3 dias',last24:'Últimas 24 h',rankBy:'Ordenar por',rankWin:'Taxa de vitória dos climbers',rankTop4:'Taxa de top 4 dos climbers',rankAvg:'Colocação média dos climbers',climberFilters:'Top climbers',yourFilters:'Seus jogos',servers:'Servidores',howTo:'Como ler esta página',windowNote:'As janelas contam os jogos dos climbers desde o início do patch (Patch inteiro) ou dos últimos 5 dias, 3 dias ou 24 horas. Suas colunas seguem o filtro "Jogos de".',smallSample:'Últimas 24 h têm poucos jogos de climbers: a maioria das comps fica abaixo de 20 jogos e aparece apagada. Leia como um sinal, não como tendência.',lightMode:'☀ Claro',darkMode:'☾ Escuro',
  yourGames:'Jogos de',thisPatch:'Este patch',wholeSet:'Set inteiro',show:'Mostrar',showAll:'Todas as comps',showBadged:'Só comps com selo',showFew:'Comps que joguei 2 vezes ou menos',
  climbers:'Top climbers',youPatch:'Você · este patch',youSet:'Você · set inteiro',comp:'Comp',games:'Jogos',winPct:'Win %',avgPlace:'Média',top4:'Top 4 %',lines:'Variações',players:'jogadores',
  clickNote:'Clique numa comp para ver o tabuleiro: os carries (as unidades com itens) têm ★, e as cores mostram o custo da unidade.',
  badgeNote:'Os selos só aparecem em comps que estão indo bem para os climbers (20+ jogos e no terço de cima pela ordem que você escolheu), por prioridade: <span class="badge b1">Aprender</span> você jogou 2 vezes ou menos neste set · <span class="badge b2">Revisitar</span> você conhece (3+ jogos neste set), mas não jogou nos últimos 7 dias · <span class="badge b3">Na rotação</span> você jogou nos últimos 7 dias. Só jogos terminados; nada ao vivo.',
  learn:'Aprender',revisit:'Revisitar',rotation:'Na rotação',empty72:'Ainda não há jogos de climbers nesta janela.',emptyAny:'Ainda não há jogos neste período.',
  noBoard:'Sem tabuleiro cadastrado para esta comp.',star:'★ = as unidades mais importantes da comp: são elas que carregam os itens.',traits:'Sinergias destas unidades: ',traitsEmblem:'Sinergias com o emblema: ',
  emblem:function(t){return 'Emblema de '+t},listed:'Listada por ',guide:'Guia: ',guides:'Guias: '}};
var PT_TRAITS={'Hyperpop':'Hiperpop','Beach Pop':'Pop Praiana','Swiftstriker':'Percussionista Veloz','Choreographer':'Coreógrafo','Classical':'Música Clássica','Manager':'Empresário','Slayer':'Dizimador','Juggernaut':'Colosso','Encore':'Bis','Arcanist':'Arcanista','Bodyguard':'Guarda-Costas','Frontman':'Líder de Banda','Mystical Instrument':'Instrumentos Místicos','Prodigy':'Prodígio','Renegade':'Renegado','Superstar':'Superestrela','Trickshot':'Disparador Elusivo'};
var PT_TYPES={'1-cost reroll':'Reroll de custo 1','2-cost reroll':'Reroll de custo 2','3-cost reroll':'Reroll de custo 3'};
var PT_LINES={'main':'principal','high cap':'força máxima','max cap':'força máxima'};
var L='en';
try{var saved=localStorage.getItem('lab-lang');if(saved==='en'||saved==='pt')L=saved;else if((navigator.language||'').toLowerCase().indexOf('pt')===0)L='pt';}
catch(e){if((navigator.language||'').toLowerCase().indexOf('pt')===0)L='pt';}
var THEME=null;try{var th=localStorage.getItem('lab-theme');if(th==='light'||th==='dark')THEME=th;}catch(e){}
var sysLight=function(){return window.matchMedia&&window.matchMedia('(prefers-color-scheme: light)').matches};
var isLight=function(){return THEME?THEME==='light':sysLight()};
function applyTheme(){if(THEME)document.documentElement.setAttribute('data-theme',THEME);else document.documentElement.removeAttribute('data-theme');
  var b=document.getElementById('theme');b.textContent=isLight()?t('darkMode'):t('lightMode');b.setAttribute('aria-pressed',isLight()?'true':'false');}
var t=function(k){return T[L][k]};
var tr8=function(x){return L==='pt'&&PT_TRAITS[x]||x};
var num=function(s){return L==='pt'?s.replace('.',','):s};
var f1=function(v){return v===null||v===undefined?'—':num(Number(v).toFixed(1))};
var f2=function(v){return v===null||v===undefined?'—':num(Number(v).toFixed(2))};
var lines=function(s){if(L!=='pt'||!s)return s;Object.keys(PT_LINES).forEach(function(k){s=s.split(k+' ').join(PT_LINES[k]+' ')});return s};
function texts(){
  document.documentElement.lang=L==='pt'?'pt-BR':'en';
  Array.prototype.forEach.call(document.querySelectorAll('[data-t]'),function(el){el.textContent=t(el.getAttribute('data-t'))});
  Array.prototype.forEach.call(document.querySelectorAll('[data-th]'),function(el){el.innerHTML=t(el.getAttribute('data-th'))});
  Array.prototype.forEach.call(document.querySelectorAll('[data-lang]'),function(b){b.setAttribute('aria-pressed',b.getAttribute('data-lang')===L?'true':'false')});
  document.getElementById('patch').textContent=D.patch;
  var up=new Date(D.updated);document.getElementById('updated').textContent=isNaN(up)?D.updated:up.toLocaleString(L==='pt'?'pt-BR':undefined);
}
var OPEN={};
function infoRow(name){
  var I=D.info[name],tr=document.createElement('tr'),td=document.createElement('td');tr.className='info';td.colSpan=10;tr.appendChild(td);
  var line=function(s){var p=document.createElement('p');p.className='meta';p.textContent=s;td.appendChild(p);return p};
  if(!I){line(t('noBoard'));return tr;}
  if(I.type)line(L==='pt'&&PT_TYPES[I.type]||I.type);
  var ch=document.createElement('div');ch.className='chips';
  I.units.forEach(function(u){var s=document.createElement('span');s.className='chip c'+u.c+(u.k?' k':'');s.textContent=(u.k?'★ ':'')+u.n;ch.appendChild(s)});
  I.emblems.forEach(function(e){var s=document.createElement('span');s.className='chip';s.textContent=t('emblem')(tr8(e));ch.appendChild(s)});
  td.appendChild(ch);
  if(I.units.some(function(u){return u.k}))line(t('star'));
  if(I.traits.length)line((I.emblems.length?t('traitsEmblem'):t('traits'))+I.traits.map(function(x){return x[0]+' '+tr8(x[1])}).join(' · '));
  if(I.sites.length)line(t('listed')+I.sites.join(', '));
  var gs=I.guides.filter(function(g){return g.url.indexOf('https://')===0});
  if(gs.length){var p=line(gs.length>1?t('guides'):t('guide'));gs.forEach(function(g,i){if(i)p.appendChild(document.createTextNode(' · '));
    var a=document.createElement('a');a.href=g.url;a.target='_blank';a.rel='noopener noreferrer';a.textContent=g.site+' ↗';p.appendChild(a);});}
  return tr;
}
var REG_NAMES={br1:'BR',na1:'NA',euw1:'EUW',eun1:'EUNE',kr:'KR',jp1:'JP',other:'?'};
var REG_ORDER=['br1','na1','euw1','eun1','kr','jp1','other'];
var ALL_REGS=REG_ORDER.filter(function(k){return D.rows.some(function(r){return r.reg&&r.reg[k]})});
var SEL={};ALL_REGS.forEach(function(k){SEL[k]=true});
function agg(r){
  if(!r.reg)return r;
  var g=0,p=0,ps=0,t4=0,wn=0,v={};
  ALL_REGS.forEach(function(k){var x=r.reg[k];if(!x||!SEL[k])return;g+=x[0];p+=x[1];ps+=x[2];t4+=x[3];wn+=x[4];
    Object.keys(x[5]).forEach(function(l){v[l]=(v[l]||0)+x[5][l]})});
  var o={};Object.keys(r).forEach(function(k){o[k]=r[k]});
  o.cg=g;o.cp=p;o.cavg=g?Math.round(100*ps/g)/100:null;o.ctop4=g?Math.round(1000*t4/g)/10:null;o.cwin=g?Math.round(1000*wn/g)/10:null;
  o.lines=Object.keys(v).sort(function(a,b){return v[b]-v[a]||(a<b?-1:1)}).map(function(l){return l+' '+Math.round(100*v[l]/g)+'%'}).join(' · ');
  return o;
}
function serverBoxes(){
  var fs=document.getElementById('servers');
  ALL_REGS.forEach(function(k){var lb=document.createElement('label'),cb=document.createElement('input');cb.type='checkbox';cb.checked=true;
    cb.addEventListener('change',function(){SEL[k]=cb.checked;draw()});lb.appendChild(cb);lb.appendChild(document.createTextNode(REG_NAMES[k]||k));fs.appendChild(lb)});
  if(ALL_REGS.length<2)fs.hidden=true;
}
var BADGE=[null,['learn','b1'],['revisit','b2'],['rotation','b3']];
function draw(){
  var w=document.getElementById('win').value,rk=document.getElementById('rank').value,sh=document.getElementById('show').value,
      you=document.getElementById('you').value;
  document.getElementById('youhead').textContent=you==='set'?t('youSet'):t('youPatch');
  document.getElementById('small').hidden=w!=='last 24h';
  var rows=D.rows.filter(function(r){return r.window===w}).map(agg).filter(function(r){return r.cg>0});
  var big=function(r){return r.cg>=20?1:0};
  var set=function(r){return D.mine[r.comp]||{sg:0,savg:null,stop4:null,swin:null,r7:0}};
  var key=function(r){return rk==='avg'?-(r.cavg==null?9:r.cavg):rk==='top4'?(r.ctop4==null?-1:r.ctop4):(r.cwin==null?-1:r.cwin)};
  var ks=rows.filter(big).map(key).sort(function(a,b){return b-a});
  var cut=ks.length?ks[Math.max(0,Math.ceil(ks.length/3)-1)]:Infinity;
  var prio=function(r){if(!big(r)||key(r)<cut)return 0;var m=set(r);return m.sg<=2?1:(m.r7===0?2:3)};
  var mg=function(r){return you==='set'?set(r).sg:r.mg};
  if(sh==='few')rows=rows.filter(function(r){return mg(r)<=2});
  if(sh==='badged')rows=rows.filter(function(r){return prio(r)>0});
  rows.sort(function(a,b){
    var d=big(b)-big(a);if(d)return d;
    d=(prio(a)||9)-(prio(b)||9);if(d)return d;
    d=key(b)-key(a);if(d)return d;
    return b.cg-a.cg;});
  var tb=document.getElementById('rows');tb.textContent='';
  if(!rows.length){var tr=document.createElement('tr'),td=document.createElement('td');td.colSpan=10;td.className='empty';
    td.textContent=t('empty72');tr.appendChild(td);tb.appendChild(tr);return;}
  rows.forEach(function(r){
    var tr=document.createElement('tr'),p=prio(r);
    tr.className=(big(r)?'':'thin')+(p===1?' try':'');
    var c=function(s,cls){var td=document.createElement('td');td.textContent=s;if(cls)td.className=cls;tr.appendChild(td);return td};
    var first=c('');var bt=document.createElement('button');bt.className='comp';bt.type='button';bt.textContent=r.comp;
    bt.setAttribute('aria-expanded',OPEN[r.comp]?'true':'false');
    bt.addEventListener('click',function(){OPEN[r.comp]=!OPEN[r.comp];draw();});first.appendChild(bt);
    if(p){var s=document.createElement('span');s.className='badge '+BADGE[p][1];s.textContent=t(BADGE[p][0]);first.appendChild(s);}
    var g=c(String(r.cg),'cg'),pl=document.createElement('span');pl.className='pl';pl.textContent=r.cp+' '+t('players');g.appendChild(pl);c(f1(r.cwin));c(f2(r.cavg));c(f1(r.ctop4));
    c(r.lines==='main 100%'?'':lines(r.lines),'lines');
    if(you==='set'){var m=set(r);c(String(m.sg));c(m.sg?f1(m.swin):'—');c(m.sg?f2(m.savg):'—');c(m.sg?f1(m.stop4):'—');}
    else{c(String(r.mg));c(r.mg?f1(r.mwin):'—');c(r.mg?f2(r.mavg):'—');c(r.mg?f1(r.mtop4):'—');}
    tb.appendChild(tr);if(OPEN[r.comp])tb.appendChild(infoRow(r.comp));});
}
Array.prototype.forEach.call(document.querySelectorAll('[data-lang]'),function(b){b.addEventListener('click',function(){
  L=b.getAttribute('data-lang');try{localStorage.setItem('lab-lang',L)}catch(e){}texts();applyTheme();draw();})});
document.getElementById('theme').addEventListener('click',function(){THEME=isLight()?'dark':'light';try{localStorage.setItem('lab-theme',THEME)}catch(e){}applyTheme();});
['win','rank','you','show'].forEach(function(id){document.getElementById(id).addEventListener('change',draw)});
serverBoxes();texts();applyTheme();draw();
})();
</script>
</body></html>
"""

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
                info: dict | None = None) -> str:
    title = html.escape(f"{player.label} · comps vs top climbers")
    data = _json_for_script({"player": player.label, "patch": patch, "updated": updated, "rows": rows,
                             "mine": mine or {}, "info": info or {}})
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
    n = 0
    for p in players:
        mine_boards = split_for_player(boards, p)
        rows = player_rows(mine_boards, comps, patch, start_ms, now_ms)
        mine = set_stats(mine_boards, (totals or {}).get(p.slug, []), comps, patch,
                         start_ms if set_start_ms is None else set_start_ms, now_ms)
        folder = os.path.join(out_dir, "p", p.slug)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "index.html"), "w", encoding="utf-8") as f:
            f.write(render_page(p, rows, patch, updated, mine, info))
        n += 1
    return n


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
