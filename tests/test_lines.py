import json
import pathlib

from lab import lines

ROOT = pathlib.Path(__file__).parent.parent
TABLE = json.load(open(ROOT / "units.json", encoding="utf-8"))


def u(name, star, items=()):
    return {"name": f"DA_{name}19", "star": star, "items": list(items)}


def test_core_synergy_is_carrys_deepest_trait():
    # Lux (Ionic Spark, Prodigy) with 5 Ionic Spark units on board -> Ionic Spark
    board = [u("Lux", 3, ["DA_JeweledGauntlet", "DA_NashorsTooth"]), u("Annie", 2), u("Aurora", 2),
             u("Shyvana", 2, ["DA_WarmogsArmor"]), u("Elise", 2), u("Jinx", 1)]
    carry, core, ctype = lines.classify(board, level=8, table=TABLE)
    assert carry == "Lux"
    assert core == "Ionic Spark"


def test_flex_when_carrys_traits_only_at_first_breakpoint():
    board = [u("Jinx", 2, ["DA_InfinityEdge", "DA_GuinsoosRageblade"]), u("Galio", 2, ["DA_WarmogsArmor"])]
    assert lines.classify(board, level=8, table=TABLE)[1] == "Flex"


def test_comp_type_reroll_by_carry_cost():
    board = [u("Lux", 3, ["DA_JeweledGauntlet", "DA_NashorsTooth"]), u("Annie", 3, ["DA_WarmogsArmor"])]
    assert lines.classify(board, level=6, table=TABLE)[2] == "2-cost reroll"


def test_comp_type_hero_augment():
    board = [u("Lillia", 3, ["DA_JeweledGauntlet", "DA_HandOfJustice", "DA_Bloodthirster"]),
             u("Galio", 2, ["DA_WarmogsArmor"])]
    assert lines.classify(board, level=8, table=TABLE)[2] == "Hero Augment"


def test_comp_type_fast9_needs_level9_and_5cost_core():
    five = [k for k, v in TABLE["units"].items() if v["cost"] == 5 and v["role"] != "Tank"][0]
    name = TABLE["units"][five]["name"].replace(" ", "")
    board = [u(name, 2, ["DA_InfinityEdge", "DA_JeweledGauntlet"]), u("Galio", 2, ["DA_WarmogsArmor"])]
    assert lines.classify(board, level=9, table=TABLE)[2] == "Fast 9"
    assert lines.classify(board, level=8, table=TABLE)[2] == "Level 8"


def test_unknown_carry_does_not_crash():
    board = [{"name": "TFT19_SomeSummon", "star": 1, "items": ["DA_InfinityEdge", "DA_JeweledGauntlet"]}]
    carry, core, ctype = lines.classify(board, level=8, table=TABLE)
    assert carry is not None and core == "Flex" and ctype == "Level 8"


def test_load_patches_reads_utc_starts_in_order(tmp_path):
    f = tmp_path / "patches.toml"
    f.write_text('[[patch]]\nstart = "2026-11-23T20:00Z"\n[[patch]]\nstart = "2026-11-20T20:00Z"\nnote = "x"\n')
    assert lines.load_patches(f) == [1795204800000, 1795464000000]  # Nov 20 and Nov 23, 20:00 UTC, oldest first


def test_load_patches_can_return_only_major_patches(tmp_path):
    f = tmp_path / "patches.toml"
    f.write_text('[[patch]]\nstart = "2026-11-20T20:00Z"\n'
                 '[[patch]]\nstart = "2026-11-23T20:00Z"\nname = "19.1"\nmajor = true\n')
    assert lines.load_patches(f, major_only=True) == [1795464000000]
    assert len(lines.load_patches(f)) == 2
