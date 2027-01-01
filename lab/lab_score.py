"""The Lab score: a hidden ranking of comps for the player pages.

Per window and per combination of servers, each comp's climber top-4 rate, average placement and win rate are
shrunk toward the average of all climber games (K virtual games), turned into percentiles among comps with at least
MIN_GAMES climber games, and weighted together with the comp's play rate. Only the resulting ORDER reaches a page.

The real weights are private: they come from the LAB_SCORE_WEIGHTS secret (JSON with top4, avg, win, play). The
equal weights below are placeholders for tests and local runs, not the ones the pages use.
"""
import json
import logging
import os
from itertools import combinations

K = 30            # virtual games at the overall average
MIN_GAMES = 20    # fewer climber games = not ranked (shown faded)
DEFAULT_WEIGHTS = {"top4": 0.25, "avg": 0.25, "win": 0.25, "play": 0.25}


def weights_from_env(env=None) -> dict:
    """Weights from the LAB_SCORE_WEIGHTS secret; placeholders when it is missing or unreadable (logged, not shown)."""
    raw = (env if env is not None else os.environ).get("LAB_SCORE_WEIGHTS", "")
    if not raw.strip():
        return dict(DEFAULT_WEIGHTS)
    try:
        w = json.loads(raw)
        out = {k: float(w[k]) for k in DEFAULT_WEIGHTS}
        if any(v < 0 for v in out.values()) or not sum(out.values()):
            raise ValueError("negative or all-zero weights")
        return out
    except (ValueError, KeyError, TypeError) as e:
        logging.warning("LAB_SCORE_WEIGHTS unreadable (%s); placeholder weights used", type(e).__name__)
        return dict(DEFAULT_WEIGHTS)


def _percentiles(values: dict, higher_better: bool = True) -> dict:
    """0-100 percentile per key; ties share their average rank."""
    keys = sorted(values, key=lambda k: values[k] if higher_better else -values[k])
    n = len(keys)
    if n == 1:
        return {keys[0]: 100.0}
    out, i = {}, 0
    while i < n:
        j = i
        while j + 1 < n and values[keys[j + 1]] == values[keys[i]]:
            j += 1
        p = 100.0 * ((i + j) / 2) / (n - 1)
        for k in keys[i:j + 1]:
            out[k] = p
        i = j + 1
    return out


def _order(sums: dict, w: dict) -> list:
    """sums = {comp: [games, top4s, wins, placement sum]} -> comps ordered best first (eligible only)."""
    G = sum(s[0] for s in sums.values())
    if not G:
        return []
    b4, bw, ba = (sum(s[1] for s in sums.values()) / G, sum(s[2] for s in sums.values()) / G,
                  sum(s[3] for s in sums.values()) / G)
    elig = {c: s for c, s in sums.items() if s[0] >= MIN_GAMES}
    if not elig:
        return []
    t4 = {c: (s[1] + K * b4) / (s[0] + K) for c, s in elig.items()}
    win = {c: (s[2] + K * bw) / (s[0] + K) for c, s in elig.items()}
    avg = {c: (s[3] + K * ba) / (s[0] + K) for c, s in elig.items()}
    play = {c: s[0] / G for c, s in elig.items()}
    p4, pw, pa, pp = _percentiles(t4), _percentiles(win), _percentiles(avg, higher_better=False), _percentiles(play)
    score = {c: w["top4"] * p4[c] + w["avg"] * pa[c] + w["win"] * pw[c] + w["play"] * pp[c] for c in elig}
    return sorted(elig, key=lambda c: (-score[c], -elig[c][0], c))


def ranks(rows: list[dict], servers: list[str], weights: dict | None = None) -> dict:
    """{"names": [comp...], "order": {window: {mask: [index into names, best first]}}}.
    mask = bitmask string over `servers` (bit i = servers[i] ticked)."""
    by = {}
    for r in rows:
        by.setdefault(r["window"], {}).setdefault(r["comp"], r.get("reg") or {})
    w = weights or DEFAULT_WEIGHTS
    names = sorted({c for win in by.values() for c in win})
    idx = {c: i for i, c in enumerate(names)}
    order = {}
    for window, comps in by.items():
        order[window] = {}
        for n in range(1, len(servers) + 1):
            for combo in combinations(range(len(servers)), n):
                mask = sum(1 << i for i in combo)
                sums = {}
                for comp, reg in comps.items():
                    s = [0, 0, 0, 0]
                    for i in combo:
                        x = reg.get(servers[i])
                        if x:
                            s[0] += x[0]; s[1] += x[3]; s[2] += x[4]; s[3] += x[2]
                    if s[0]:
                        sums[comp] = s
                order[window][str(mask)] = [idx[c] for c in _order(sums, w)]
    return {"names": names, "order": order}
