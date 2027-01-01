"""The hidden Lab score: only the ORDER of comps reaches a page, per window and server combination."""
from lab import lab_score


def row(comp, window, reg):
    return {"comp": comp, "window": window, "reg": reg}


def reg(g, t4, w, avg, srv="br1"):
    return {srv: [g, g // 2, round(avg * g), t4, w, {"main": g}]}


def test_order_follows_top4_first_then_avg_win_and_play_rate():
    rows = [row("Safe", "whole patch", reg(100, 80, 10, 3.2)), row("Coin flip", "whole patch", reg(100, 50, 30, 4.4)),
            row("Weak", "whole patch", reg(100, 40, 5, 5.0))]
    out = lab_score.ranks(rows, ["br1"], {"top4": 0.4, "avg": 0.3, "win": 0.2, "play": 0.1})
    assert out["names"] == ["Coin flip", "Safe", "Weak"]
    assert out["order"]["whole patch"]["1"] == [1, 0, 2]   # Safe, Coin flip, Weak


def test_comps_under_20_games_are_not_ranked():
    rows = [row("Big", "whole patch", reg(50, 30, 8, 4.0)), row("Tiny", "whole patch", reg(19, 19, 19, 1.0))]
    out = lab_score.ranks(rows, ["br1"])
    assert [out["names"][i] for i in out["order"]["whole patch"]["1"]] == ["Big"]


def test_small_samples_are_pulled_toward_the_average():
    # 21 games at 90% top 4 should not beat 900 games at 75% after shrinking toward a ~60% baseline
    rows = [row("Lucky", "whole patch", reg(21, 19, 3, 3.0)), row("Proven", "whole patch", reg(900, 675, 180, 3.1)),
            row("Base", "whole patch", reg(900, 400, 90, 4.6))]
    names = lab_score.ranks(rows, ["br1"])
    order = [names["names"][i] for i in names["order"]["whole patch"]["1"]]
    assert order.index("Proven") < order.index("Lucky")


def test_one_order_per_server_combination_keyed_by_bitmask():
    rows = [row("A", "whole patch", {"br1": [40, 20, 120, 30, 10, {"main": 40}], "kr": [40, 20, 200, 10, 1, {"main": 40}]}),
            row("B", "whole patch", {"br1": [40, 20, 200, 10, 1, {"main": 40}], "kr": [40, 20, 120, 30, 10, {"main": 40}]})]
    out = lab_score.ranks(rows, ["br1", "kr"])
    n = out["names"]
    assert [n[i] for i in out["order"]["whole patch"]["1"]] == ["A", "B"]   # BR only
    assert [n[i] for i in out["order"]["whole patch"]["2"]] == ["B", "A"]   # KR only
    assert set(out["order"]["whole patch"]) == {"1", "2", "3"}


def test_no_scores_or_weights_leave_the_module():
    out = lab_score.ranks([row("A", "whole patch", reg(30, 20, 5, 3.5))], ["br1"])
    assert set(out) == {"names", "order"} and all(isinstance(i, int) for i in out["order"]["whole patch"]["1"])


def test_weights_come_from_the_secret_and_fall_back_to_placeholders():
    assert lab_score.weights_from_env({}) == lab_score.DEFAULT_WEIGHTS
    assert lab_score.weights_from_env({"LAB_SCORE_WEIGHTS": '{"top4":0.5,"avg":0.1,"win":0.3,"play":0.1}'})["win"] == 0.3
    for bad in ("not json", '{"top4":1}', '{"top4":-1,"avg":0,"win":0,"play":0}', '{"top4":0,"avg":0,"win":0,"play":0}'):
        assert lab_score.weights_from_env({"LAB_SCORE_WEIGHTS": bad}) == lab_score.DEFAULT_WEIGHTS


def test_the_public_code_holds_only_equal_placeholder_weights():
    assert len(set(lab_score.DEFAULT_WEIGHTS.values())) == 1


def test_weights_change_the_order():
    rows = [row("Top4", "whole patch", reg(100, 80, 5, 3.6)), row("Wins", "whole patch", reg(100, 55, 40, 3.7))]
    n = lambda o: [o["names"][i] for i in o["order"]["whole patch"]["1"]]
    assert n(lab_score.ranks(rows, ["br1"], {"top4": 1, "avg": 0, "win": 0, "play": 0})) == ["Top4", "Wins"]
    assert n(lab_score.ranks(rows, ["br1"], {"top4": 0, "avg": 0, "win": 1, "play": 0})) == ["Wins", "Top4"]
