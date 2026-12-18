"""The release archive and the public copy blocks agree with the live exporter."""
import json
import zipfile

from tools.level_weights import pack
from wow_forever_coach import gearexport


def test_release_pack_covers_every_spec_and_import(tmp_path):
    doc = pack.pack()
    page = pack.as_page(doc)
    names = set()
    assert len(doc["specs"]) == 27
    for name, profiles in doc["specs"].items():
        cls, spec = name.split("/")
        assert len(profiles) == 8
        assert [(p["from"], p["to"], p["mode"]) for p in profiles][-2:] == [(60, 60, "pve"), (60, 60, "pvp")]
        for p in profiles:
            weights = gearexport.bracket_weights(cls, spec, p["mode"], p["to"])
            assert {k: v["weight"] for k, v in p["stats"].items()} == weights
            for v in p["stats"].values():
                assert v["kind"] in {"computed", "ranked", "judged"}
                assert set(v["sources"]) <= doc["sources"].keys() | doc["judgments"].keys()
            pawn = p["pawn"]
            tag = pawn.split('"')[1]
            assert tag not in names and pawn in page
            names.add(tag)
            assert pawn.split('": ')[1] == gearexport.pawn_string(cls, spec, p["mode"], p["to"]).split('": ')[1]
        for mode, val in doc["flb"][name].items():
            assert val == gearexport.flb_string(cls, spec, mode) and val in page
    assert len(names) == 216
    target = tmp_path / "weights-pack.zip"
    pack.write(target, doc)
    first = target.read_bytes()
    pack.write(target, doc)
    assert first == target.read_bytes()
    with zipfile.ZipFile(target) as archive:
        assert archive.testzip() is None
        assert json.loads(archive.read("weights.json")) == doc
        assert len(archive.read("imports.txt").split(b"FLB1;")) - 1 == 54
        assert b'["DRUID/feral"]=' in archive.read("weights.lua")
        assert b"Judgment table" in archive.read("METHOD.md")
        assert json.loads(archive.read("recipe/data/level-weights.json"))["rules"] == doc["rules"]
        baselines = json.loads(archive.read("recipe/damage-baselines.json"))
        assert baselines and all(row["base_dps"] > 0 and row["dps_per_point"] for row in baselines.values())
