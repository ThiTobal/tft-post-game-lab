"""Match a final board against the accepted comp catalog (game hub plan, Workstream A.4; matcher v2, Dec 22).

Weighted score (agreed by Tobsss, Dec 21): starred units (the itemized core) weigh KEY_WEIGHT, the rest
FILLER_WEIGHT; score = weight of the signature's units on the board / the signature's total weight. Every line of a
comp (main + variants) is scored and the comp keeps its best line. exact: score >= EXACT; likely: >= LIKELY.
Placement 7-8 at level <= 7 = early death, matched on the starred units only.
Best candidate: exact over likely, then more weight on the board, then higher score, then more of the board's
itemized units (units holding items) in the signature, then the larger signature.
A tie still left is capped at `likely`, the comp is picked by name, and the tied names are returned for the run
summary. Reroll comps (Type 1/2/3-cost reroll): a starred unit on the board at 3-star holding items adds
REROLL_3STAR_BONUS to the weight on board (a bonus only; the score is capped at 1.0).
Collab Sona is decided apart (Tobsss, Dec 21 + Dec 24), and only when Sona holds SONA_ITEMS items: another comp's
`exact` wins (Sona is its cap); else Sona with Collab active = Collab Sona `exact`, over a `likely`; else Sona with
nothing else matching = Collab Sona `likely`. With Sona under 3 items the board is matched as if she weren't special.
"""
import argparse
import json
import logging
import os
import sqlite3
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Literal, NamedTuple

from lab import carry as carry_mod, catalog, db
from lab.catalog import Comp

EXACT = 0.8
LIKELY = 0.6
KEY_WEIGHT = 3
FILLER_WEIGHT = 1
EARLY_MAX_LEVEL = 7
EARLY_PLACEMENTS = {7, 8}
MAX_TIE_LINES = 20  # run log / summary; every stored board is matched, so ties can run into the thousands
COLLAB_TRAIT = "DA_Collab19"
SONA = "Sona"
SONA_ITEMS = 3            # Collab Sona only when Sona holds 3 items (Tobsss, Dec 24: Game 113 had a bare bench Sona)
REROLL_3STAR_BONUS = 2    # reroll comps: a starred unit that is 3-star and holds items adds this to the weight on board
REROLL_TYPES = {"1-cost reroll", "2-cost reroll", "3-cost reroll"}

Label = Literal["exact", "likely", "unmatched", "early death"]


class Match(NamedTuple):
    page_id: str | None
    label: Label
    variant: str | None = None   # which line matched: "main", a variant's label, or "variant N"
    ctype: str | None = None     # the matched comp's Game Log Comp type
    ties: list[str] = []


def _is_collab_sona(comp: Comp) -> bool:
    return "collab sona" in comp.name.lower()


def _score(sig, board: set[str], bonus_units: set[str] = frozenset()) -> tuple[int, int]:
    """(weight on board, total weight). bonus_units: starred units that earn the reroll 3-star bonus here."""
    w = lambda u: KEY_WEIGHT if u in sig.keys else FILLER_WEIGHT
    on = sum(w(u) for u in sig.units if u in board) + REROLL_3STAR_BONUS * len(sig.keys & bonus_units)
    return on, sum(w(u) for u in sig.units)


def _result(comp: Comp | None, label: Label, variant: str | None = None, ties=None) -> Match:
    if comp is None:
        return Match(None, label)
    return Match(comp.page_id, label, variant, comp.ctype, ties or [])


def match_with_ties(board_units: Iterable[str], level: int | None, placement: int, catalog: list[Comp],
                    traits: Iterable[str] = (), itemized: Iterable[str] = (),
                    item_counts: Mapping[str, int] | None = None, stars: Mapping[str, int] | None = None) -> Match:
    board = set(board_units)
    item_counts = dict(item_counts or {})
    held = (set(itemized) | {u for u, n in item_counts.items() if n}) & board  # units holding at least one item
    three_star_held = {u for u in held if (stars or {}).get(u, 0) >= 3}
    if placement in EARLY_PLACEMENTS and level is not None and level <= EARLY_MAX_LEVEL:
        cands = []
        for comp in catalog:
            for sig in comp.signatures:
                keys_on = sig.keys & board
                if keys_on:
                    weight = sum(KEY_WEIGHT for _ in keys_on) + sum(FILLER_WEIGHT for u in (sig.units - sig.keys) & board)
                    cands.append((-len(keys_on), -weight, comp.name, sig.label, comp))
        if not cands:
            return Match(None, "early death")
        best = min(cands, key=lambda c: c[:4])
        return _result(best[4], "early death", best[3])

    collab = next((c for c in catalog if _is_collab_sona(c)), None)
    scored = []
    for comp in catalog:
        if comp is collab:
            continue
        best_key = None
        bonus = three_star_held if comp.ctype in REROLL_TYPES else set()
        for sig in comp.signatures:
            on, total = _score(sig, board, bonus)
            if not total:
                continue
            share = min(on / total, 1.0)
            rank = 2 if share >= EXACT else 1 if share >= LIKELY else 0
            if not rank:
                continue
            key = (rank, on, share, len(sig.units & held), total)
            if best_key is None or key > best_key[0]:
                best_key = (key, sig.label)
        if best_key:
            scored.append((best_key[0], best_key[1], comp))

    best = None
    if scored:
        top = max(k for k, _, _ in scored)
        tied = sorted(((v, c) for k, v, c in scored if k == top), key=lambda vc: vc[1].name)
        variant, winner = tied[0]
        if len(tied) > 1:
            best = _result(winner, "likely", variant, [c.name for _, c in tied])
        else:
            best = _result(winner, "exact" if top[0] == 2 else "likely", variant)

    if collab is not None and SONA in board and item_counts.get(SONA, 0) >= SONA_ITEMS:
        if best is not None and best.label == "exact":
            return best                                   # another comp fits the whole board: Sona is its cap
        if COLLAB_TRAIT in set(traits):
            return _result(collab, "exact", "main")       # Sona with Collab active beats a likely match
        if best is None:
            return _result(collab, "likely", "main")      # nothing else matches at all
    return best or Match(None, "unmatched")


def match(board_units: Iterable[str], level: int | None, placement: int, catalog: list[Comp],
          traits: Iterable[str] = (), itemized: Iterable[str] = (), item_counts: Mapping[str, int] | None = None,
          stars: Mapping[str, int] | None = None) -> tuple[str | None, Label]:
    r = match_with_ties(board_units, level, placement, catalog, traits, itemized, item_counts, stars)
    return r.page_id, r.label


def board_names(units: list[dict], table: dict) -> list[str]:
    """Riot character ids -> display names as in units.json (unknown ids, e.g. summons, keep their id)."""
    return [table["units"].get(carry_mod.key(u["name"]), {}).get("name", u["name"]) for u in units]


def relabel_all(conn: sqlite3.Connection, comps: list[Comp], table: dict, ties: list[str] | None = None) -> int:
    """Match every stored board (Tobsss's and any others) and store comp_page_id / comp_match / comp_variant /
    comp_type. Returns rows changed."""
    rows = conn.execute("SELECT match_id, puuid, platform, units_json, traits_json, level, placement, comp_page_id,"
                        " comp_match, comp_variant, comp_type FROM matches").fetchall()
    updates = []
    for mid, puuid, platform, units_json, traits_json, level, place, *old in rows:
        if (platform or "").lower().startswith("pbe") or mid.upper().startswith("PBE"):
            if old != [None, None, None, None]:  # PBE games are left out of comp checks (Tobsss, Dec 21)
                updates.append((None, None, None, None, mid, puuid))
            continue
        units = json.loads(units_json)
        names = board_names(units, table)
        counts, stars = {}, {}
        for n, u in zip(names, units):  # duplicates: keep the best copy
            counts[n] = max(counts.get(n, 0), len(u.get("items") or []))
            stars[n] = max(stars.get(n, 0), u.get("star", u.get("tier", 0)) or 0)
        r = match_with_ties(names, level, place, comps, json.loads(traits_json or "[]"), item_counts=counts,
                            stars=stars)
        if r.ties and ties is not None:
            ties.append(' = '.join(r.ties))
        new = [r.page_id, r.label, r.variant, r.ctype]
        if new != old:
            updates.append((*new, mid, puuid))
    with conn:
        conn.executemany("UPDATE matches SET comp_page_id = ?, comp_match = ?, comp_variant = ?, comp_type = ?"
                         " WHERE match_id = ? AND puuid = ?", updates)
    return len(updates)


def _summary(lines: list[str]) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path and lines:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser(description="Label every stored board with its comp from the Notion catalog")
    ap.add_argument("--db", default="lab.db")
    ap.add_argument("--units", default="units.json")
    args = ap.parse_args(argv)
    token = os.environ.get("NOTION_TOKEN")
    if not token:
        logging.warning("NOTION_TOKEN not set; comp matching skipped (previous labels kept)")
        return 0
    from lab.notion_sync import Notion
    table = json.load(open(args.units, encoding="utf-8"))
    known = {u["name"] for u in table["units"].values()}
    try:
        comps = catalog.load_catalog(Notion(token), known)
    except catalog.CatalogUnavailable as exc:
        msg = f"Comp catalog unavailable ({exc}); keeping previous labels"
        logging.warning(msg)
        print(f"::warning::{msg}")
        _summary([f"### ⚠️ {msg}"])
        return 0
    if not comps:
        msg = "Comp catalog has no accepted comps yet; boards left unlabelled"
        logging.warning(msg)
        _summary([f"### {msg}"])
        return 0
    conn = db.connect(args.db)
    ties: list[str] = []
    changed = relabel_all(conn, comps, table, ties=ties)
    # PBE boards carry no label (NULL)
    counts = Counter(r[0] or "no label (PBE)" for r in conn.execute("SELECT comp_match FROM matches"))
    logging.info("Comp matching: %s accepted comps, %s boards relabelled; %s", len(comps), changed,
                 ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    if ties:
        logging.info("Comp matching: %s boards tie between comps (labelled likely); first %s:", len(ties),
                     min(len(ties), MAX_TIE_LINES))
    for t in ties[:MAX_TIE_LINES]:
        logging.info("  tie (labelled likely): %s", t)
    lines = [f"Comp matching: {len(comps)} accepted comps; " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))]
    if ties:
        lines.append(f"{len(ties)} boards tie between comps (labelled likely); a distinguishing unit in a signature fixes it:")
        lines += [f"- {t}" for t in ties[:MAX_TIE_LINES]]
    _summary(lines)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
