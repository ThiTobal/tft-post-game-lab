import json
import pathlib

from lab import carry

UNITS = carry.load_units(str(pathlib.Path(__file__).parent.parent / "units.json"))


def u(name, star, items=()):
    return {"name": f"DA_{name}19", "star": star, "items": list(items)}


def test_key_normalises_riot_names():
    assert carry.key("DA_MissFortune19") == "missfortune"
    assert carry.key("DA_KSante19") == "ksante"


def test_damage_items_beat_utility_items_for_same_type_carries():
    # Game 2 pattern: Yuumi with damage AP items, Taliyah with Morello/Void (utility)
    board = [u("Yuumi", 2, ["DA_NashorsTooth", "DA_StrikersFlail", "DA_JeweledGauntlet"]),
             u("Taliyah", 1, ["DA_SpearOfShojin", "DA_VoidStaff", "DA_Morellonomicon"]),
             u("Galio", 2, ["DA_GargoyleStoneplate", "DA_Bloodthirster"])]
    c, t = carry.pick(board, UNITS)
    assert c == "Yuumi" and t == "Galio"


def test_tank_role_never_picked_as_carry():
    board = [u("Galio", 3, ["DA_GargoyleStoneplate", "DA_GargoyleStoneplate", "DA_WarmogsArmor"]),
             u("Bard", 2, ["DA_GuinsoosRageblade", "DA_JeweledGauntlet", "DA_VoidStaff"])]
    c, t = carry.pick(board, UNITS)
    assert (c, t) == ("Bard", "Galio")


def test_artifact_pulls_toward_main_unit():
    board = [u("Viego", 3, ["DA_HandOfJustice", "DA_EdgeOfNight", "DA_InfinityEdge"]),
             u("Zac", 2, ["DA_WarmogsArmor", "DA_Artifact_TheIndomitable", "DA_IonicSpark"]),
             u("Taric", 2, ["DA_TacticiansCrown"])]
    c, t = carry.pick(board, UNITS)
    assert (c, t) == ("Viego", "Zac")


def test_no_tank_returns_none():
    board = [u("Jinx", 2, ["DA_InfinityEdge"]), u("Lux", 3, ["DA_JeweledGauntlet"])]
    assert carry.pick(board, UNITS)[1] is None


def test_three_star_three_cost_beats_two_star_four_cost():
    assert carry._rank({"cost": 3}, 3) > carry._rank({"cost": 4}, 2)
    assert carry._rank({"cost": 3}, 2) > carry._rank({"cost": 4}, 1)


def test_hero_augment_tank_with_damage_items_counts_as_carry():
    # e.g. Lillia's Hero Augment turns a tank into an AP bruiser
    board = [u("Lillia", 3, ["DA_JeweledGauntlet", "DA_HandOfJustice", "DA_Bloodthirster"]),
             u("Galio", 2, ["DA_GargoyleStoneplate", "DA_WarmogsArmor"]),
             u("Annie", 2, [])]
    assert carry.pick(board, UNITS) == ("Lillia", "Galio")


def test_tank_role_with_tank_items_stays_tank():
    # Game 7: Elise 3-star with tank items is the tank even though her BiS shows carry items
    board = [u("Elise", 3, ["DA_ProtectorsVow", "DA_SpiritVisage", "DA_GargoyleStoneplate"]),
             u("MissFortune", 2, ["DA_SpearOfShojin", "DA_LastWhisper", "DA_InfinityEdge"])]
    assert carry.pick(board, UNITS) == ("Miss Fortune", "Elise")


def test_tank_with_one_damage_item_and_artifact_stays_tank():
    # Game 2: Galio with Gargoyle + Bloodthirster + Hellfire Hatchet is still the tank
    board = [u("Galio", 2, ["DA_GargoyleStoneplate", "DA_Bloodthirster", "DA_Artifact_HellfireHatchet"]),
             u("Yuumi", 2, ["DA_NashorsTooth", "DA_StrikersFlail", "DA_JeweledGauntlet"])]
    assert carry.pick(board, UNITS) == ("Yuumi", "Galio")


def test_hero_augment_needs_three_stars():
    board = [u("Lillia", 2, ["DA_JeweledGauntlet", "DA_HandOfJustice"]),
             u("Jinx", 2, ["DA_InfinityEdge", "DA_GuinsoosRageblade"])]
    assert carry.pick(board, UNITS)[0] == "Jinx"


def test_non_hero_tank_with_two_damage_items_stays_tank():
    board = [u("Galio", 3, ["DA_Bloodthirster", "DA_HandOfJustice", "DA_WarmogsArmor"]),
             u("Jinx", 2, ["DA_InfinityEdge"])]
    assert carry.pick(board, UNITS) == ("Jinx", "Galio")


def test_units_json_lists_seven_hero_augments():
    assert sorted(k for k, v in UNITS.items() if v.get("hero_augment")) == \
        ["annie", "elise", "kennen", "lillia", "olaf", "renekton", "sett"]


def test_key_maps_odd_match_ids_to_units_json():
    assert carry.key("DA_Nunu19") == "nunuwillump"
    assert carry.key("DA_Seraphine19_Indie") == "seraphine"
    assert carry.key("DA_Akali_TrueDamage19") == "akalitd"
    assert carry.key("DA_AkaliKDA19") == "akalikda"


# --- Tobsss's rulings, Nov 21 (flex items, survival items, emblems, cost hierarchy) ---

def test_flex_items_make_smeech_the_carry_game_11():
    # Bloodthirster / Sterak's / Titan's are fighter items on non-tank units
    board = [u("Mel", 2, ["DA_JeweledGauntlet", "DA_SpearOfShojin", "DA_StrikersFlail"]),
             u("Smeech", 2, ["DA_Bloodthirster", "DA_SteraksGage", "DA_TitansResolve"]),
             u("Kayle", 2, ["DA_GuinsoosRageblade", "DA_HextechGunblade", "DA_RedBuff"]),
             u("Rell", 2, ["DA_GargoyleStoneplate", "DA_WarmogsArmor", "DA_SpiritVisage"])]
    assert carry.pick(board, UNITS) == ("Smeech", "Rell")


def test_five_cost_two_star_beats_four_cost_two_star_case_a():
    board = [u("Yone", 2, ["DA_Bloodthirster", "DA_TitansResolve", "DA_Artifact_Mittens"]),
             u("Aphelios", 2, ["DA_GuinsoosRageblade", "DA_InfinityEdge", "DA_RedBuff"]),
             u("DrMundo", 2, ["DA_Heartsteel19_Emblem", "DA_SpiritVisage", "DA_ProtectorsVow"])]
    assert carry.pick(board, UNITS)[0] == "Aphelios"


def test_artifact_tips_a_close_call_case_b():
    board = [u("MissFortune", 2, ["DA_GuinsoosRageblade", "DA_Deathblade", "DA_SpearOfShojin"]),
             u("Smeech", 1, ["DA_SteraksGage", "DA_Artifact_DeathsDefiance", "DA_GuinsoosRageblade"]),
             u("Rell", 1, ["DA_GargoyleStoneplate", "DA_SteadfastHeart"])]
    assert carry.pick(board, UNITS)[0] == "Smeech"


def test_survival_items_count_as_utility_case_c():
    # Edge of Night and Quicksilver keep Yone alive; Alune's items are all damage
    board = [u("KSante", 2, ["DA_SteadfastHeart", "DA_WarmogsArmor", "DA_SunfireCape"]),
             u("Alune", 2, ["DA_JeweledGauntlet", "DA_BlueBuff", "DA_NashorsTooth"]),
             u("Yone", 2, ["DA_Quicksilver", "DA_SteraksGage", "DA_EdgeOfNight"])]
    assert carry.pick(board, UNITS)[0] == "Alune"


def test_emblem_is_weaker_than_a_damage_item_case_d():
    board = [u("Janna", 1, ["DA_HextechGunblade", "DA_ArchangelsStaff", "DA_ArchangelsStaff"]),
             u("LeeSin", 1, ["DA_SteraksGage", "DA_OceanSong19_Emblem", "DA_Heavenscale19_HeavenlyPrayer"]),
             u("Wukong", 2, ["DA_Crownguard", "DA_WarmogsArmor", "DA_SteadfastHeart"])]
    assert carry.pick(board, UNITS)[0] == "Janna"


def test_fighter_kitted_tank_is_not_the_tank():
    # Nov 23 ruling: a tank with only fighter items isn't the tank that game (replaces the Nov 21 assumption)
    board = [u("Galio", 2, ["DA_SteraksGage", "DA_TitansResolve", "DA_Bloodthirster"]),
             u("Bard", 2, ["DA_GuinsoosRageblade", "DA_JeweledGauntlet"])]
    assert carry.pick(board, UNITS)[1] != "Galio"


def test_hierarchy_tiebreak_needs_same_star_level():
    # 1-cost 3★ reroll carry with a Radiant item is not overridden by a 1★ 5-cost sharing a trait
    board = [u("Ziggs", 3, ["DA_GuinsoosRageblade", "DA_JeweledGauntlet", "DA_GiantSlayer_Radiant"]),
             u("Teemo", 1, ["DA_RabadonsDeathcap", "DA_Morellonomicon", "DA_JeweledGauntlet"])]
    assert carry.pick(board, UNITS)[0] == "Ziggs"


# --- Tobsss, Nov 21 (2): artifacts count like Radiants; synergy breaks ties ---

TRAITS = json.load(open(pathlib.Path(__file__).parent.parent / "units.json", encoding="utf-8"))["traits"]


def test_artifact_counts_as_full_item_in_hierarchy_rule():
    # Jinx's artifact gives her 3 full items, so a 5-cost 2★ Gwen with only 2 doesn't take over
    board = [u("Jinx", 2, ["DA_GuinsoosRageblade", "DA_InfinityEdge", "DA_Artifact_GoldCollector"]),
             u("Gwen", 2, ["DA_JeweledGauntlet", "DA_RabadonsDeathcap"])]
    assert carry.pick(board, UNITS, TRAITS)[0] == "Jinx"


def _heartsteel_duo(extra):
    return [u("Yone", 2, ["DA_Bloodthirster", "DA_SteraksGage", "DA_TitansResolve"]),
            u("Alune", 2, ["DA_JeweledGauntlet", "DA_RabadonsDeathcap", "DA_SpearOfShojin"])] + extra


def test_synergy_breaks_tie_toward_slayer_yone():
    board = _heartsteel_duo([u("Kayn", 2), u("Camille", 2), u("Briar", 1)])  # 4 Slayers
    assert carry.pick(board, UNITS, TRAITS)[0] == "Yone"


def test_synergy_breaks_tie_toward_manager_alune():
    board = _heartsteel_duo([u("Leona", 2), u("DrMundo", 2)])  # 3 Managers (Alune, Leona, Mundo)
    assert carry.pick(board, UNITS, TRAITS)[0] == "Alune"


def test_synergy_tiebreak_never_overrides_cost_and_stars():
    # Aphelios 5-cost 2★ stays the carry even with 4 Slayers around Yone (4-cost 2★)
    board = [u("Yone", 2, ["DA_Bloodthirster", "DA_SteraksGage", "DA_TitansResolve"]),
             u("Aphelios", 2, ["DA_GuinsoosRageblade", "DA_InfinityEdge", "DA_GiantSlayer"]),
             u("Kayn", 2), u("Camille", 2), u("Briar", 1)]
    assert carry.pick(board, UNITS, TRAITS)[0] == "Aphelios"


# --- Tobsss, Nov 21 (3): Last Whisper is a damage item only next to Infinity Edge (crit synergy) ---

def test_last_whisper_with_infinity_edge_counts_as_damage_game_7():
    board = [u("Elise", 3, ["DA_ProtectorsVow", "DA_SpiritVisage", "DA_GargoyleStoneplate"]),
             u("Annie", 2), u("Tibbers", 2), u("Shyvana", 1), u("Aurora", 2),
             u("Jinx", 2, ["DA_GuinsoosRageblade", "DA_KrakensFury"]),
             u("Gwen", 2, ["DA_HandOfJustice", "DA_NashorsTooth"]),
             u("MissFortune", 2, ["DA_SpearOfShojin", "DA_LastWhisper", "DA_InfinityEdge"])]
    assert carry.pick(board, UNITS, TRAITS)[0] == "Miss Fortune"


def test_last_whisper_alone_stays_utility():
    board = [u("MissFortune", 2, ["DA_LastWhisper", "DA_LastWhisper"]),
             u("Jinx", 2, ["DA_GuinsoosRageblade", "DA_InfinityEdge"])]
    assert carry.pick(board, UNITS, TRAITS)[0] == "Jinx"


# --- Tobsss, Nov 23: fighter-kitted tanks are carries; Titan's Resolve is a survival item ---

def test_tank_with_only_fighter_items_is_the_carry_game_21():
    # Renekton (Tank role, Hero Augment) 3★ with Titan's + Bloodthirster + Sterak's is not the tank that game
    board = [u("Taric", 2), u("Zoe", 2), u("Swain", 1),
             u("Renekton", 3, ["DA_TitansResolve", "DA_Bloodthirster", "DA_SteraksGage"]),
             u("Sett", 2, ["DA_ThiefsGloves", "DA_Bloodthirster", "DA_HextechGunblade"]),
             u("Illaoi", 2, ["DA_TearOfTheGoddess", "DA_DragonsClaw"])]
    assert carry.pick(board, UNITS, TRAITS)[0] == "Renekton"


def test_titans_resolve_is_survival_so_bis_viego_beats_briar_game_25():
    board = [u("Briar", 3, ["DA_SteraksGage", "DA_Deathblade", "DA_TitansResolve"]),
             u("Viego", 3, ["DA_HandOfJustice", "DA_EdgeOfNight", "DA_InfinityEdge"]),
             u("Amumu", 3, ["DA_Crownguard", "DA_Evenshroud", "DA_SpiritVisage"]),
             u("Kayn", 2), u("Yone", 2, ["DA_ThiefsGloves", "DA_SteraksGage", "DA_Quicksilver"])]
    assert carry.pick(board, UNITS, TRAITS) == ("Viego", "Amumu")


def test_tank_keeps_tank_role_when_any_item_is_a_tank_item():
    board = [u("Galio", 2, ["DA_SteraksGage", "DA_Bloodthirster", "DA_GargoyleStoneplate"]),
             u("Bard", 2, ["DA_GuinsoosRageblade", "DA_JeweledGauntlet"])]
    assert carry.pick(board, UNITS, TRAITS) == ("Bard", "Galio")


def test_one_star_fighter_tank_is_an_item_holder_game_20():
    board = [u("Jhin", 2, ["DA_Deathblade", "DA_Deathblade", "DA_LastWhisper"]),
             u("Vi", 1, ["DA_SteraksGage", "DA_Bloodthirster", "DA_TitansResolve"]),
             u("Thresh", 2, ["DA_GargoyleStoneplate", "DA_SpiritVisage", "DA_Crownguard"])]
    assert carry.pick(board, UNITS, TRAITS)[0] == "Jhin"


def test_same_cost_more_stars_wins_at_equal_damage_items_game_24():
    board = [u("Jax", 3, ["DA_TitansResolve", "DA_Bloodthirster", "DA_ArchangelsStaff"]),
             u("RenataGlasc", 2, ["DA_BlueBuff_Radiant", "DA_HextechGunblade", "DA_Morellonomicon"]),
             u("Nasus", 2, ["DA_SteadfastHeart"])]
    assert carry.pick(board, UNITS, TRAITS)[0] == "Jax"


def test_same_cost_two_star_with_full_kit_beats_one_star_game_27():
    # Graves 2★ (Titan's + Juggernaut Emblem + Sterak's) over Aurora 1★ (Shojin x2 + Gunblade), both 4-cost
    board = [u("Taric", 2), u("Zac", 2, ["DA_GargoyleStoneplate", "DA_SpiritVisage", "DA_GargoyleStoneplate"]),
             u("Aurora", 1, ["DA_SpearOfShojin", "DA_SpearOfShojin", "DA_HextechGunblade"]),
             u("Pyke", 1, ["DA_InfinityEdge", "DA_OceanSong19_Emblem", "DA_EdgeOfNight"]),
             u("Graves", 2, ["DA_TitansResolve", "DA_Juggernaut19_Emblem", "DA_SteraksGage"])]
    assert carry.pick(board, UNITS, TRAITS)[0] == "Graves"


def test_duplicate_items_each_count_toward_a_fighter_kit():
    board = [u("Renekton", 3, ["DA_Bloodthirster", "DA_Bloodthirster", "DA_SteraksGage"]),
             u("Zoe", 2, ["DA_JeweledGauntlet"])]
    assert carry.pick(board, UNITS, TRAITS)[0] == "Renekton"
