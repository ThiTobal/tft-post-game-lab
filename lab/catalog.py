"""Read the accepted comps from the Notion Comps DB (game hub plan, Workstream A.3; matcher v2, Dec 22).

A signature lists the comp's standard board: champion display names as in units.json / the Game Log's Main carry
options, comma-separated. Units marked `*` are the itemized core (the units that hold items); a signature can mark
several. `Variant signatures` holds one signature per line; a line may start with a label ("high cap: ...").
A variant without any `*` keeps the main line's starred units. Unknown names are reported in the run log and
dropped, never guessed.
"""
import logging
from dataclasses import dataclass

from lab.notion_sync import _notion_error, data_source_id

COMPS_ENV = "NOTION_COMPS_ID"  # the Comps DB's data source ID (a repository secret, never in code)
# Comps DB `Type` -> Game Log `Comp type` (Tobsss, Dec 21: a 4-cost carry board is "Level 8" in the Game Log)
COMP_TYPES = {"Fast 8": "Level 8", "Fast 9": "Fast 9", "1-cost reroll": "1-cost reroll",
              "2-cost reroll": "2-cost reroll", "3-cost reroll": "3-cost reroll"}


class CatalogUnavailable(Exception):
    """Notion could not be read; callers keep their previous labels."""


@dataclass(frozen=True)
class Signature:
    label: str              # "main", the variant's own label ("high cap"), or "variant N"
    units: frozenset[str]   # every unit on the line, starred ones included
    keys: frozenset[str]    # starred units (the itemized core)


@dataclass(frozen=True)
class Comp:
    page_id: str
    name: str
    signatures: tuple[Signature, ...]
    ctype: str | None = None  # Game Log Comp type, mapped from the Comps DB Type
    type_label: str | None = None  # the Comps DB Type as written (Fast 8, 2-cost reroll ...), shown on player pages
    guide_url: str | None = None   # the Comps DB Stats link (a public guide or stats page)
    listed_by: tuple = ()          # sites that list the comp
    guide_urls: tuple = ()         # Comps DB "Guide links", one URL per line (overrides guide_url when filled)
    emblems: tuple = ()            # Comps DB "Emblems": trait names the board needs from emblems
    situational: bool = False      # Comps DB "Situational" checkbox: never a Practice pick, hidden by default


def parse_signature(text: str, known: set[str]) -> tuple[str | None, frozenset[str], frozenset[str], list[str]]:
    """(label or None, units incl. starred, starred units, unknown names)."""
    canon = {k.lower(): k for k in known}
    label, body = None, text or ""
    if ":" in body:
        head, body = body.split(":", 1)
        label = head.strip() or None
    units, keys, unknown = set(), set(), []
    for raw in body.split(","):
        name = raw.strip()
        starred = name.endswith("*")
        name = name.rstrip("*").strip()
        if not name:
            continue
        real = canon.get(" ".join(name.split()).lower())
        if real is None:
            unknown.append(name)
            continue
        units.add(real)
        if starred:
            keys.add(real)
    return label, frozenset(units), frozenset(keys), unknown


def _text(prop: dict | None) -> str:
    prop = prop or {}
    return "".join(r.get("plain_text", "") for r in prop.get("rich_text") or prop.get("title") or [])


def comps_from_pages(pages: list[dict], known: set[str]) -> list[Comp]:
    out = []
    for page in pages:
        pr = page["properties"]
        name = _text(pr.get("Name")) or page["id"]
        _, units, keys, unknown = parse_signature(_text(pr.get("Board signature")), known)
        for u in unknown:
            logging.warning('Comp "%s": unknown champion "%s" in signature', name, u)
        if not keys:
            logging.warning('Comp "%s" skipped: its Board signature needs at least one unit marked with *', name)
            continue
        sigs = [Signature("main", units, keys)]
        n = 0
        for line in _text(pr.get("Variant signatures")).splitlines():
            if not line.strip():
                continue
            n += 1
            label, v_units, v_keys, unknown = parse_signature(line, known)
            for u in unknown:
                logging.warning('Comp "%s": unknown champion "%s" in a variant signature', name, u)
            if not v_keys:
                v_keys = keys
                v_units = v_units | keys
            sigs.append(Signature(label or f"variant {n}", v_units, v_keys))
        type_label = ((pr.get("Type") or {}).get("select") or {}).get("name")
        ctype = COMP_TYPES.get(type_label)
        guide = (pr.get("Stats link") or {}).get("url")
        listed = tuple(o["name"] for o in (pr.get("Listed by") or {}).get("multi_select") or [])
        guides = tuple(u.strip() for u in _text(pr.get("Guide links")).splitlines() if u.strip())
        emblems = tuple(e.strip() for e in _text(pr.get("Emblems")).split(",") if e.strip())
        situational = bool((pr.get("Situational") or {}).get("checkbox"))
        out.append(Comp(page["id"], name, tuple(sigs), ctype, type_label, guide, listed, guides, emblems, situational))
    return out

def load_catalog(notion, known: set[str]) -> list[Comp]:
    """Accepted comps, all pages. Any Notion failure raises CatalogUnavailable (never a partial list)."""
    body = {"page_size": 100, "filter": {"property": "Catalog status", "select": {"equals": "accepted"}}}
    pages, cursor = [], None
    try:
        while True:
            if cursor:
                body["start_cursor"] = cursor
            res = notion.call("POST", f"/data_sources/{data_source_id(COMPS_ENV)}/query", body)
            pages += res["results"]
            if not res.get("has_more"):
                break
            cursor = res["next_cursor"]
    except Exception as exc:
        raise CatalogUnavailable(_notion_error(exc)) from exc
    return comps_from_pages(pages, known)
