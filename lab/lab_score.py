"""The Lab score (v1, Tobsss + Claude, Dec 31): a hidden ranking of comps for the player pages.

Per window and per combination of servers, each comp's climber top-4 rate, average placement and win rate are
shrunk toward the average of all climber games (K virtual games), turned into percentiles among comps with at least
MIN_GAMES climber games, and weighted together with the comp's play rate. Only the resulting ORDER reaches a page:
never the scores, the weights or this formula (Tobsss: the weighting stays private).
"""
from itertools import combinations

K = 30            # virtual games at the overall average
MIN_GAMES = 20    # fewer climber games = not ranked (shown faded)
W_TOP4, W_AVG, W_WIN, W_PLAY = 0.45, 0.20, 0.20, 0.15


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


def _order(sums: dict) -> list:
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
    score = {c: W_TOP4 * p4[c] + W_AVG * pa[c] + W_WIN * pw[c] + W_PLAY * pp[c] for c in elig}
    return sorted(elig, key=lambda c: (-score[c], -elig[c][0], c))


def ranks(rows: list[dict], servers: list[str]) -> dict:
    """{"names": [comp...], "order": {window: {mask: [index into names, best first]}}}.
    mask = bitmask string over `servers` (bit i = servers[i] ticked)."""
    by = {}
    for r in rows:
        by.setdefault(r["window"], {}).setdefault(r["comp"], r.get("reg") or {})
    names = sorted({c for w in by.values() for c in w})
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
                order[window][str(mask)] = [idx[c] for c in _order(sums)]
    return {"names": names, "order": order}
