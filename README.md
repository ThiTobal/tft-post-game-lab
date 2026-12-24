# TFT Post-Game Lab

Private post-game study tool for one Teamfight Tactics player, Tobsss (Tobsss#BOIS, BR). This repository holds the code only; the data lives in a private repository.

**Finished matches only.** No live or in-game features, no scouting of current opponents, no augment data from the API, no MMR or alternative ladder. Not monetized; no data is sold or shared.

## What it does

Every 6 hours (every 3 hours on January 6–10, around a major patch) a GitHub Actions job (`.github/workflows/ingest.yml`):

1. **Pulls Tobsss's completed matches** and stores all 8 final boards of each lobby (`lab/ingest.py`). A board = placement, level, traits, units, items.
2. **Pulls the ranked games of the top 25 climbers per region** and keeps only each climber's own board (`lab/climbers.py`). Climbers = most LP gained in Master+ over the last 3 days, from public ladder LP changes; the list is read from a private repository. Regions: BR and NA, plus KR and EUW for 72 hours after a major patch.
3. **Matches each board to a comp** from a list Tobsss curates from public tier lists (`lab/catalog.py`, `lab/comp_match.py`).
4. **Writes Tobsss's own ranked and normal games** to his private Notion game log (`lab/notion_sync.py`). Climbers' boards and names never go to Notion.
5. **Writes aggregates per comp and patch** to a private Notion table: games, players, average placement, top-4 rate and win rate for the climbers, next to Tobsss's own numbers (`lab/comp_stats.py`).
6. **Saves the database** to the private data repository. Match data past the retention limit is deleted at the start of each run.

The only viewer is Tobsss, through a private page that reads his Notion tables and never calls the Riot API.

## Riot API usage

| Endpoint | Purpose |
|---|---|
| `account-v1` `/riot/account/v1/accounts/by-riot-id/{gameName}/{tagLine}` | PUUID of each followed player (cached) |
| `tft-match-v1` `/tft/match/v1/matches/by-puuid/{puuid}/ids` | Recent match IDs |
| `tft-match-v1` `/tft/match/v1/matches/{matchId}` | Match details, new IDs only |

The climbers step makes at most 600 requests per run; Tobsss's own games add a few. A client-side rate limiter (19 per second, 95 per 2 minutes) keeps requests under the key's limits and honors `Retry-After` (`lab/riot.py`).

## Data and privacy

- **Storage:** one SQLite database in a separate private repository, as a single commit replaced on every run, so no older copy stays in git history.
- **Retention:** Riot match data is kept for the current and previous major patch (a "b" patch doesn't count), 10 weeks at most, then deleted. Patch dates are in `patches.toml`. Tobsss's own Notion game log is kept, without the automatic final-board lines.
- **Logs:** Actions logs here are public, so they print counts and never Riot IDs, match IDs or Notion page IDs (`tests/test_public_logs.py`).
- **API key:** an encrypted GitHub Actions secret, never in code. All requests use HTTPS.

## Comp matching

A comp's signature lists its standard board; units marked `*` are the itemized core. Core units weigh 3, the rest 1. Score = weight of the signature's units on the board ÷ its total weight: `exact` ≥ 0.80, `likely` ≥ 0.60, else `unmatched`. A 7th or 8th place at level 7 or lower is an `early death`, matched on core units only. Comps can have variants, and the best line counts. In reroll comps, a core unit that reached 3★ and holds items adds 2 to the weight on the board (a bonus only; the score never goes above 1). The Collab Sona comp only counts when Sona holds 3 items, and an `exact` match with another comp still wins. Labels are recomputed on every run, so a newly accepted comp reaches older games. A comp Tobsss set by hand in Notion is never changed.

## Configuration

| Name | Kind | Content |
|---|---|---|
| `RIOT_API_KEY_REVIEW` | secret | Riot API key |
| `NOTION_TOKEN` | secret | Notion integration token |
| `NOTION_GAME_LOG_ID`, `NOTION_COMPS_ID`, `NOTION_COMP_STATS_ID` | secret | Data source IDs of the three Notion databases |
| `DATA_REPO_TOKEN` | secret | Fine-grained token: Contents read/write on the data repository only |
| `CLIMBERS_DATA_TOKEN`, `CLIMBERS_DATA_REPO` | secret | Read-only token for the climber list's repository, and its `owner/name` |
| `DATA_REPO` | variable | `owner/name` of the private data repository |

Tests: `pip install -r requirements.txt && python -m pytest -q`

## Legal

TFT Post-Game Lab isn't endorsed by Riot Games and doesn't reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games, and all associated properties are trademarks or registered trademarks of Riot Games, Inc.
