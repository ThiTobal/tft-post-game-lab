"""Name a board's line, and read patch start times.

A line = Core synergy + Main carry + Comp type (Tobsss's Game Log taxonomy):
- carry: lab.carry.pick (Tobsss's rules)
- core synergy: the carry's trait with the most breakpoints reached on the board;
  "Flex" when none of the carry's traits is past its first breakpoint
- comp type: Hero Augment (carry is a Hero Augment champion at 3 stars),
  N-cost reroll (3-star carry costing 1-3), Fast 9 (level 9+ and a 5-cost carry or a 2-star 5-cost), else Level 8.
Uses finished matches only.
"""
import datetime as dt
import tomllib
from collections import Counter

from lab import carry as carry_mod

# A PROJECT PBE lobby has 5+ registered players (any division); its division is the one with the most
# players, ties going to the higher division. Checked on Tobsss's Games 1-15 (Nov 21): his PROJECT PBE
# Games 9-13 had 5-8 registered players, his other games 1-4.
PROJECT_LOBBY = 5


def _info(table: dict, name: str) -> dict:
    return table["units"].get(carry_mod.key(name), {})


def classify(board: list[dict], level: int, table: dict) -> tuple[str | None, str | None, str | None]:
    """Return (carry, core synergy, comp type) for one final board."""
    carry, _tank = carry_mod.pick(board, table["units"], table.get("traits"))
    if not carry:
        return None, None, None
    seen, counts = set(), Counter()
    carry_unit, five_cost_2star = None, False
    for unit in board:
        info = _info(table, unit["name"])
        if not info:
            continue
        if info["name"] == carry and carry_unit is None:
            carry_unit = (unit, info)
        if info.get("cost") == 5 and unit.get("star", 1) >= 2:
            five_cost_2star = True
        if info["name"] in seen:
            continue
        seen.add(info["name"])
        for t in info.get("traits", []):
            counts[t] += 1
    if carry_unit is None:  # carry not in units.json (summon, new unit): no trait data
        return carry, "Flex", "Level 8"
    unit, info = carry_unit
    best = (0, 0, None)
    for t in info.get("traits", []):
        bps = table["traits"].get(t, {}).get("breakpoints")
        if not bps:
            continue
        reached = sum(1 for b in bps if counts[t] >= b)
        best = max(best, (reached, counts[t], t))
    core = best[2] if best[0] >= 2 else "Flex"
    star, cost = unit.get("star", 1), info.get("cost", 1)
    if info.get("hero_augment") and star >= 3:
        ctype = "Hero Augment"
    elif star >= 3 and cost <= 3:
        ctype = f"{cost}-cost reroll"
    elif level >= 9 and (cost == 5 or five_cost_2star):
        ctype = "Fast 9"
    else:
        ctype = "Level 8"
    return carry, core, ctype


def load_majors(path) -> list[tuple[int, str]]:
    """(start ms, name) of every major patch in patches.toml, oldest first."""
    with open(path, "rb") as f:
        data = tomllib.load(f)
    out = [(int(dt.datetime.fromisoformat(p["start"].replace("Z", "+00:00")).timestamp() * 1000), p["name"])
           for p in data.get("patch", []) if p.get("major")]
    return sorted(out)


def load_patches(path, major_only: bool = False) -> list[int]:
    """Patch start times (ms, oldest first) from patches.toml: [[patch]] start = "2026-11-23T20:00Z".
    Riot's API reports every PBE game as "TFT Unreal Version ?.?.?.?", so patches are kept by hand.
    major_only: only lines with major = true (19.1, 19.2 ...), which set how long data is kept."""
    with open(path, "rb") as f:
        data = tomllib.load(f)
    starts = [dt.datetime.fromisoformat(p["start"].replace("Z", "+00:00")) for p in data.get("patch", [])
              if p.get("major") or not major_only]
    return sorted(int(t.timestamp() * 1000) for t in starts)
