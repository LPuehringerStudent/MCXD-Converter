"""Golden round-trip tests: unpack -> (edit) -> repack against 5.57.mcdx."""

import yaml

from conftest import SAMPLE, canonical, read_zip, regions_by_id, repack
from mcdx_utils import MATH_NS

WORKSHEET = "mathcad/worksheet.xml"


def _load(unpacked):
    with open(unpacked / "worksheet.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _save(unpacked, data):
    with open(unpacked / "worksheet.yaml", "w", encoding="utf-8") as f:
        yaml.dump(data, f, allow_unicode=True, sort_keys=False)


def _region(data, math_string):
    return next(r for r in data["regions"] if r.get("math_string") == math_string)


def test_unedited_roundtrip_is_byte_identical(unpacked, tmp_path):
    out = tmp_path / "out.mcdx"
    assert repack(str(unpacked), str(out)) == 0
    original, repacked = read_zip(SAMPLE), read_zip(str(out))
    assert sorted(original) == sorted(repacked)
    for name in original:
        assert original[name] == repacked[name], name


def test_edit_touches_only_the_edited_region(unpacked, tmp_path):
    data = _load(unpacked)
    region = _region(data, "N := [[33.18], [0]]")
    region["math_string"] = "N := [[33.19], [0]]"
    _save(unpacked, data)

    out = tmp_path / "out.mcdx"
    assert repack(str(unpacked), str(out)) == 0

    original = regions_by_id(read_zip(SAMPLE)[WORKSHEET])
    repacked = regions_by_id(read_zip(str(out))[WORKSHEET])
    assert list(original) == list(repacked)
    edited = str(region["region_id"])
    for rid in original:
        if rid != edited:
            assert canonical(original[rid]) == canonical(repacked[rid]), f"region {rid} changed"

    reals = [e.text for e in repacked[edited].iter(f"{{{MATH_NS}}}real")]
    assert "33.19" in reals and "33.18" not in reals


def test_edited_region_keeps_identifier_labels(unpacked, tmp_path):
    data = _load(unpacked)
    region = next(r for r in data["regions"] if str(r["region_id"]) == "1")
    assert region["math_string"].endswith("/ 2}}")
    region["math_string"] = region["math_string"].replace("/ 2}}", "/ 3}}")
    _save(unpacked, data)

    out = tmp_path / "out.mcdx"
    assert repack(str(unpacked), str(out)) == 0

    rid = str(region["region_id"])
    before = regions_by_id(read_zip(SAMPLE)[WORKSHEET])[rid]
    after = regions_by_id(read_zip(str(out))[WORKSHEET])[rid]
    ids = lambda r: [(e.text, dict(e.attrib)) for e in r.iter(f"{{{MATH_NS}}}id")]
    assert ids(before) == ids(after)
    assert b"ns0:" not in read_zip(str(out))[WORKSHEET]


def test_unparseable_edit_fails_without_writing(unpacked, tmp_path, capsys):
    data = _load(unpacked)
    _region(data, "N := [[33.18], [0]]")["math_string"] = "N := (("
    _save(unpacked, data)

    out = tmp_path / "out.mcdx"
    assert repack(str(unpacked), str(out)) == 1
    assert not out.exists()
    assert "cannot parse math string" in capsys.readouterr().err


def test_allow_fallback_keeps_original_math(unpacked, tmp_path, capsys):
    data = _load(unpacked)
    region = _region(data, "N := [[33.18], [0]]")
    region["math_string"] = "N := (("
    _save(unpacked, data)

    out = tmp_path / "out.mcdx"
    assert repack(str(unpacked), str(out), allow_fallback=True) == 0
    assert "keeping the original math" in capsys.readouterr().out
    rid = str(region["region_id"])
    before = regions_by_id(read_zip(SAMPLE)[WORKSHEET])[rid]
    after = regions_by_id(read_zip(str(out))[WORKSHEET])[rid]
    assert canonical(before) == canonical(after)


def _layout(worksheet_xml):
    """(region-id, parent region-id) for every region, in document order."""
    from lxml import etree
    from mcdx_utils import WS_NS
    root = etree.fromstring(worksheet_xml)
    tag = f"{{{WS_NS}}}region"
    return [
        (r.get("region-id"), next((a.get("region-id") for a in r.iterancestors(tag)), None))
        for r in root.iter(tag)
    ]


def test_edit_keeps_region_layout(unpacked, tmp_path):
    data = _load(unpacked)
    _region(data, "N := [[33.18], [0]]")["math_string"] = "N := [[33.19], [0]]"
    _save(unpacked, data)

    out = tmp_path / "out.mcdx"
    assert repack(str(unpacked), str(out)) == 0
    assert _layout(read_zip(str(out))[WORKSHEET]) == _layout(read_zip(SAMPLE)[WORKSHEET])


def test_edited_inline_math_stays_in_its_text_region(unpacked, tmp_path):
    data = _load(unpacked)
    nested = next(r for r in data["regions"] if r.get("parent_region_id") and r["type"] == "math")
    nested["math_string"] = "x"
    _save(unpacked, data)

    out = tmp_path / "out.mcdx"
    assert repack(str(unpacked), str(out)) == 0
    worksheet = read_zip(str(out))[WORKSHEET]
    assert _layout(worksheet) == _layout(read_zip(SAMPLE)[WORKSHEET])
    region = regions_by_id(worksheet)[str(nested["region_id"])]
    assert [e.text for e in region.iter(f"{{{MATH_NS}}}id")] == ["x"]


def test_unpack_reads_text_from_xaml_package(unpacked):
    data = _load(unpacked)
    text = {str(r["region_id"]): r.get("text") for r in data["regions"] if r["type"] == "text"}
    assert text["0"] == "5.57"


def test_text_edit_goes_into_flowdocument(unpacked, tmp_path):
    data = _load(unpacked)
    region = next(r for r in data["regions"] if str(r["region_id"]) == "0")
    region["text"] = "5.58"
    _save(unpacked, data)
    out = tmp_path / "out.mcdx"
    assert repack(str(unpacked), str(out)) == 0
    edited = regions_by_id(read_zip(str(out))[WORKSHEET])["0"]
    assert "".join(edited.itertext()) == "5.58"


# --- repack on top of the Worksheet core -------------------------------------

def _infos(path):
    import zipfile
    with zipfile.ZipFile(path) as z:
        return [(i.filename, i.compress_type) for i in z.infolist()]


def test_unedited_repack_is_the_source_file(unpacked, tmp_path):
    out = tmp_path / "out.mcdx"
    assert repack(str(unpacked), str(out)) == 0
    assert out.read_bytes() == open(SAMPLE, "rb").read()


def test_edit_keeps_entry_order_and_compression(unpacked, tmp_path):
    data = _load(unpacked)
    _region(data, "N := [[33.18], [0]]")["math_string"] = "N := [[1], [0]]"
    _save(unpacked, data)
    out = tmp_path / "out.mcdx"
    assert repack(str(unpacked), str(out)) == 0
    assert _infos(str(out)) == _infos(SAMPLE)


def test_edited_asset_is_picked_up(unpacked, tmp_path):
    app = unpacked / "assets" / "docProps" / "app.xml"
    app.write_bytes(app.read_bytes().replace(b"</properties>", b"<!-- edited --></properties>"))
    (unpacked / "assets" / "extra.txt").write_text("new part")
    out = tmp_path / "out.mcdx"
    assert repack(str(unpacked), str(out)) == 0
    parts = read_zip(str(out))
    assert b"<!-- edited -->" in parts["docProps/app.xml"]
    assert parts["extra.txt"] == b"new part"
    assert [n for n, _ in _infos(str(out))][:-1] == [n for n, _ in _infos(SAMPLE)]  # new part goes last


def test_deleted_asset_is_dropped(unpacked, tmp_path):
    (unpacked / "assets" / "mathcad" / "footer.xml").unlink()
    out = tmp_path / "out.mcdx"
    assert repack(str(unpacked), str(out)) == 0
    assert "mathcad/footer.xml" not in read_zip(str(out))


def test_directory_unpacked_by_older_version_still_repacks(unpacked, tmp_path):
    (unpacked / ".original.mcdx").unlink()
    data = _load(unpacked)
    _region(data, "N := [[33.18], [0]]")["math_string"] = "N := [[1], [0]]"
    _save(unpacked, data)
    out = tmp_path / "out.mcdx"
    assert repack(str(unpacked), str(out)) == 0
    assert sorted(read_zip(str(out))) == sorted(read_zip(SAMPLE))
    assert b"<ml:real>1</ml:real>" in read_zip(str(out))[WORKSHEET]

