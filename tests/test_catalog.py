import logging

import pytest

from lab import catalog
from lab.notion_sync import Notion

KNOWN = {"Jhin", "Vladimir", "Thresh", "Sona", "Mel", "Vayne", "Graves", "Nunu & Willump", "Twisted Fate"}


S = catalog.Signature


def test_parse_signature_reads_several_stars():
    label, units, keys, unknown = catalog.parse_signature("Zeri*, Vladimir*, Rell, Smeech*, Bard", KNOWN | {"Zeri", "Rell", "Smeech", "Bard"})
    assert label is None and unknown == []
    assert keys == frozenset({"Zeri", "Vladimir", "Smeech"})
    assert units == frozenset({"Zeri", "Vladimir", "Rell", "Smeech", "Bard"})


def test_parse_signature_reads_a_label():
    label, units, keys, _ = catalog.parse_signature("high cap: Jhin*, Sona, Mel", KNOWN)
    assert label == "high cap" and keys == frozenset({"Jhin"}) and units == frozenset({"Jhin", "Sona", "Mel"})


def test_parse_signature_reports_unknown_names():
    _, units, keys, unknown = catalog.parse_signature("Jhin*, Sonna", KNOWN)
    assert keys == frozenset({"Jhin"}) and units == frozenset({"Jhin"}) and unknown == ["Sonna"]


def test_parse_is_case_and_space_insensitive():
    _, units, keys, _ = catalog.parse_signature("  jhin * ,nunu & willump,  TWISTED FATE* ", KNOWN)
    assert keys == frozenset({"Jhin", "Twisted Fate"}) and units == frozenset({"Jhin", "Nunu & Willump", "Twisted Fate"})


def _page(pid, name, sig, variants="", status="accepted", ctype=None):
    rt = lambda s: [{"plain_text": s}] if s else []
    pr = {"Name": {"title": rt(name)}, "Board signature": {"rich_text": rt(sig)},
          "Variant signatures": {"rich_text": rt(variants)}, "Catalog status": {"select": {"name": status}}}
    if ctype:
        pr["Type"] = {"select": {"name": ctype}}
    return {"id": pid, "properties": pr}


def test_signature_without_any_star_is_skipped(caplog):
    caplog.set_level(logging.WARNING)
    comps = catalog.comps_from_pages([_page("a", "No star", "Jhin, Thresh"), _page("c", "Empty", "")], KNOWN)
    assert comps == []
    assert caplog.text.count("skipped") == 2


def test_variants_get_their_label_or_a_number():
    [c] = catalog.comps_from_pages([_page("v", "Vayne Trickshot", "Vayne*, Graves, Thresh",
                                          "high cap: Vayne*, Graves*, Mel\nVayne*, Twisted Fate, Thresh")], KNOWN)
    assert [s.label for s in c.signatures] == ["main", "high cap", "variant 2"]
    assert c.signatures[1].keys == frozenset({"Vayne", "Graves"})


def test_variant_without_star_keeps_the_main_keys():
    [c] = catalog.comps_from_pages([_page("v", "Vayne", "Vayne*, Graves*, Thresh", "Twisted Fate, Thresh")], KNOWN)
    assert c.signatures[1] == S("variant 1", frozenset({"Vayne", "Graves", "Twisted Fate", "Thresh"}),
                                frozenset({"Vayne", "Graves"}))


def test_unknown_name_is_logged_with_the_comp_name(caplog):
    caplog.set_level(logging.WARNING)
    [c] = catalog.comps_from_pages([_page("j", "Classical Jhin", "Jhin*, Vlad, Thresh")], KNOWN)
    assert c.signatures[0].units == frozenset({"Jhin", "Thresh"})
    assert 'Comp "Classical Jhin": unknown champion "Vlad"' in caplog.text


def test_type_maps_to_the_game_log_comp_type():
    pages = [_page("a", "A", "Jhin*", ctype="Fast 8"), _page("b", "B", "Jhin*", ctype="Fast 9"),
             _page("c", "C", "Jhin*", ctype="2-cost reroll"), _page("d", "D", "Jhin*", ctype="Flex"),
             _page("e", "E", "Jhin*")]
    assert [c.ctype for c in catalog.comps_from_pages(pages, KNOWN)] == ["Level 8", "Fast 9", "2-cost reroll", None, None]


def test_snapshot_of_the_dec_22_catalog_parses_without_unknown_names(caplog):
    import json, pathlib
    caplog.set_level(logging.WARNING)
    table = json.load(open("units.json", encoding="utf-8"))
    known = {u["name"] for u in table["units"].values()}
    pages = json.loads((pathlib.Path(__file__).parent / "fixtures" / "comps_snapshot_2026-12-22.json").read_text())
    comps = catalog.comps_from_pages(pages, known)
    assert len(comps) == len(pages) and caplog.text == ""


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body, self.headers, self.text = status, body, {}, str(body)

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"{self.status_code}", response=self)


class Session:
    def __init__(self, responses):
        self.responses, self.bodies = list(responses), []

    def request(self, method, url, headers=None, json=None, timeout=None):
        self.bodies.append((method, url, json))
        return self.responses.pop(0)


def test_load_catalog_reads_only_accepted_and_pages():
    s = Session([Resp(200, {"results": [_page("a", "Classical Jhin", "Jhin*, Vladimir, Thresh")],
                            "has_more": True, "next_cursor": "c2"}),
                 Resp(200, {"results": [_page("b", "Juggernaut Vayne", "Vayne*, Graves")], "has_more": False})])
    comps = catalog.load_catalog(Notion("t", session=s), KNOWN)
    assert [c.name for c in comps] == ["Classical Jhin", "Juggernaut Vayne"]
    method, url, body = s.bodies[0]
    assert method == "POST" and url.endswith(f"/data_sources/comps-ds/query")
    assert body["filter"] == {"property": "Catalog status", "select": {"equals": "accepted"}}
    assert s.bodies[1][2]["start_cursor"] == "c2"


def test_load_catalog_raises_on_notion_error():
    s = Session([Resp(404, {"message": "Could not find database"})])
    with pytest.raises(catalog.CatalogUnavailable, match="Could not find database"):
        catalog.load_catalog(Notion("t", session=s), KNOWN)


def test_comp_carries_type_label_guide_link_and_listing_sites():
    page = _page("j", "Classical Jhin", "Jhin*, Thresh", ctype="Fast 8")
    page["properties"]["Stats link"] = {"url": "https://tftacademy.com/tierlist/comps/x"}
    page["properties"]["Listed by"] = {"multi_select": [{"name": "TFT Academy"}, {"name": "TFTLab"}]}
    [c] = catalog.comps_from_pages([page], KNOWN)
    assert (c.type_label, c.guide_url, c.listed_by) == ("Fast 8", "https://tftacademy.com/tierlist/comps/x",
                                                         ("TFT Academy", "TFTLab"))
    [bare] = catalog.comps_from_pages([_page("b", "Bare", "Jhin*")], KNOWN)
    assert (bare.type_label, bare.guide_url, bare.listed_by) == (None, None, ())


def test_comp_reads_guide_links_and_emblems():
    page = _page("k", "Emblem comp", "Jhin*, Thresh")
    page["properties"]["Guide links"] = {"rich_text": [{"plain_text": "https://a.example/1\n\n https://b.example/2 "}]}
    page["properties"]["Emblems"] = {"rich_text": [{"plain_text": "Swiftstriker, Rock"}]}
    [c] = catalog.comps_from_pages([page], KNOWN)
    assert c.guide_urls == ("https://a.example/1", "https://b.example/2") and c.emblems == ("Swiftstriker", "Rock")


def test_comp_reads_the_situational_checkbox():
    page = _page("s", "Collab Sona", "Jhin*, Thresh")
    page["properties"]["Situational"] = {"checkbox": True}
    [c] = catalog.comps_from_pages([page], KNOWN)
    [plain] = catalog.comps_from_pages([_page("p", "Plain", "Jhin*")], KNOWN)
    assert c.situational is True and plain.situational is False
