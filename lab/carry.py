"""Guess the main carry and main tank of a final board (Tobsss's rules, 2026-11-19).

1. Two carries of the same type: the one with damage items is the carry; utility items (Morello, Void Staff...) mean support.
2. Closest to BiS (from units.json) wins ties.
3. Hierarchy: 4-cost > 3 > 2 > 1, star level shifts it (2-star 4-cost ~ 3-star 3-cost > 2-star 3-cost > 1-star 4-cost).
4. (Board shape -> comp type is handled elsewhere.)
5. Artifacts and radiants almost always sit on the main carry or tank.
Champions with role Tank are tank candidates; they also become carry candidates when they hold 2+ damage items
(Hero Augments: champions marked hero_augment in units.json convert at 3 stars with 2+ damage items;
any other tank needs 3 damage items). Carry/Utility/Bruiser are carry candidates.
Hierarchy (Tobsss, Nov 20): 3-star 3-cost > 2-star 4-cost.
"""
import json
from collections import Counter
import re

UTILITY = {"Morellonomicon", "VoidStaff", "SpiritVisage", "LastWhisper", "Redemption", "ZekesHerald",
           "ZephyrS", "Zephyr", "Shroud", "ShroudOfStillness", "TacticiansCrown", "ThiefsGloves", "SunfireCape",
           "EvenShroud", "ChaliceOfPower", "LocketOfTheIronSolari", "Crownguard",
           "EdgeOfNight", "Quicksilver"}  # survival items count as utility (Tobsss, Nov 21)
TANK = {"WarmogsArmor", "GargoyleStoneplate", "SpiritVisage", "BrambleVest", "DragonsClaw", "SunfireCape",
        "ProtectorsVow", "Redemption", "Crownguard", "TitansResolve", "SteraksGage", "EvenShroud", "AdaptiveHelm"}


# Match IDs whose names differ from units.json keys (seen in PBE data, Nov 20)
ALIASES = {"nunu": "nunuwillump", "seraphineindie": "seraphine", "akalitruedamage": "akalitd"}


# Flex items: fighter (damage) items on non-tank units, mediocre tank items on tanks (Tobsss, Nov 21)
FLEX = {"Bloodthirster", "SteraksGage", "TitansResolve"}
# Titan's Resolve: part of a fighter kit (Renekton/Smeech), but a survival item, not damage (Tobsss, Nov 23)
SURVIVAL_FLEX = {"TitansResolve"}


def _damage_value(n: str, is_tank_role: bool, held: frozenset = frozenset()) -> float:
    """How much one full item counts toward 'carry items' for this unit (`held` = all its items)."""
    if n == "LastWhisper" and "InfinityEdge" in held:
        return 1.0  # crit synergy with Infinity Edge; alone it's utility (Tobsss, Nov 21)
    if "Emblem" in n:
        return 0.5  # weaker than a full damage item (Tobsss, Nov 21)
    if n in SURVIVAL_FLEX:
        return 0.0
    if n in FLEX:
        return 0.0 if is_tank_role else 1.0
    return 0.0 if n in UTILITY or n in TANK else 1.0


def key(name: str) -> str:
    name = re.sub(r"^(DA_|TFT\d*_)", "", name)
    name = re.sub(r"^19_", "", name)
    name = re.sub(r"19(?=$|_)", "", name)
    k = re.sub(r"[^a-z]", "", name.lower())
    return ALIASES.get(k, k)


def load_units(path: str) -> dict:
    return json.load(open(path, encoding="utf-8"))["units"]


def _item(i: str) -> str:
    return re.sub(r"^(DA_|TFT\d*_Item_|TFT\d*_)", "", i)


def _full(items):
    return [i for i in items if "Component" not in i]


def _special(items) -> int:
    return sum(1 for i in items if "Artifact" in i or "Radiant" in i)


def _rank(info: dict, star: int) -> float:
    return info.get("cost", 1) + 1.25 * star


def load_traits(path: str) -> dict:
    return json.load(open(path, encoding="utf-8"))["traits"]


def _breakpoints_reached(trait_names, counts, traits: dict) -> int:
    return sum(sum(1 for b in traits.get(t, {}).get("breakpoints", []) if counts[t] >= b) for t in trait_names)


def pick(units: list[dict], table: dict, traits: dict | None = None) -> tuple[str | None, str | None]:
    """Return (carry name, tank name) for a final board; either can be None.
    `traits` (units.json "traits") enables the synergy tie-break."""
    carries, tanks = [], []
    for u in units:
        info = table.get(key(u["name"]), {"name": key(u["name"]), "cost": 1, "role": "Carry", "bis": []})
        items = _full(u.get("items", []))
        names = [_item(i) for i in items]
        bis = {_item(i) for i in info.get("bis", [])}
        rank = _rank(info, u.get("star", 1))
        special = _special(items)
        is_tank_role = info.get("role") == "Tank"
        held = frozenset(n.replace("_Radiant", "").replace("Radiant", "") for n in names)
        # Fighter kit (Tobsss, Nov 23): a tank whose items are all fighter/carry items isn't the tank that game
        plain = [n.replace("_Radiant", "").replace("Radiant", "") for n in names]  # keeps duplicates
        fighter = sum(1 for n in plain if n in FLEX or "Artifact" in n or (n not in UTILITY and n not in TANK))
        # 1★ tanks holding fighter items are item holders, not carries
        fighter_tank = is_tank_role and (
            (info.get("hero_augment") and u.get("star", 1) >= 3 and fighter >= 2)
            or (not info.get("hero_augment") and u.get("star", 1) >= 2 and len(names) >= 3 and fighter == len(names)))
        if fighter_tank:
            is_tank_role = False  # flex items count as damage for it from here on
        damage = sum(_damage_value(n, is_tank_role, held) for n in names)
        if is_tank_role:
            tank_items = sum(1 for n in names if n in TANK)
            tanks.append((tank_items * 1.5 + special * 2 + rank * 0.5, info["name"]))
        plain_damage = sum(1 for n in names if n not in UTILITY and n not in TANK
                           and "Artifact" not in n and "Radiant" not in n)
        # Hero Augment champions are almost always 3-starred when converted (Tobsss)
        if info.get("hero_augment"):
            converted = fighter_tank or (u.get("star", 1) >= 3 and plain_damage >= 2)
        else:
            converted = fighter_tank or (is_tank_role and plain_damage >= 3)
        if not is_tank_role or converted:
            score = damage * 2 + len(bis & set(names)) * 1.0 + special * 2 + rank * 0.6
            # Radiants and artifacts count as full damage items here (Tobsss, Nov 21)
            full_damage = sum(1 for n in names if "Artifact" in n
                              or _damage_value(n.replace("_Radiant", "").replace("Radiant", ""), is_tank_role, held) == 1.0)
            # kit items: anything a carry holds on purpose (damage, fighter, emblem, artifact), not utility/tank
            kit = sum(1 for n in plain if "Artifact" in n or "Emblem" in n or n in FLEX
                      or (n not in UTILITY and n not in TANK))
            carries.append((score, info["name"], rank, full_damage, set(info.get("traits", [])), u.get("star", 1),
                            info.get("cost"), kit))
    carry = None
    # exact score ties go to the unit with more full damage items, not to alphabetical order
    if carries and max(carries, key=lambda c: c[0])[0] > 0:
        best = max(carries, key=lambda c: (c[0], c[3]))
        # Hierarchy (Tobsss, Nov 21): a higher-tier unit sharing a trait with the pick wins
        # if it has at least the same stars and as many full damage items (Radiants and artifacts count)
        # (e.g. 5-cost 2★ over 4-cost 2★, both Heartsteel)
        for c in sorted(carries, key=lambda c: -c[2]):
            # same cost, more stars, at least as many damage items: the higher star unit carries (Nov 23)
            # (Nov 23, Game 27: a full kit counts, not only damage items)
            same_cost_more_stars = c[6] == best[6] and c[5] > best[5] and c[7] >= best[7]
            if same_cost_more_stars or (c[2] > best[2] and c[4] & best[4] and c[5] >= best[5] and c[3] >= best[3]):
                best = c
                break
        # Synergy tie-break (Tobsss, Nov 21): same tier and same full damage items → the unit whose own
        # traits (not shared with the other) reach more breakpoints on this board wins. Cost/stars stay primary.
        if traits:
            counts, seen = Counter(), set()
            for unit in units:
                info = table.get(key(unit["name"]))
                if info and info["name"] not in seen:
                    seen.add(info["name"])
                    counts.update(info.get("traits", []))
            for c in carries:
                # doubt = same tier and either the same full damage items or (near-)equal scores
                if c is best or c[2] != best[2] or (c[3] != best[3] and abs(c[0] - best[0]) > 0.5):
                    continue
                shared = c[4] & best[4]
                if _breakpoints_reached(c[4] - shared, counts, traits) > _breakpoints_reached(best[4] - shared, counts, traits):
                    best = c
        carry = best[1]
    tanks = [t for t in tanks if t[1] != carry]
    tank = max(tanks)[1] if tanks else None
    return carry, tank
