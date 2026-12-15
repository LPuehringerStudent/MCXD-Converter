"""Tests for the Worksheet core API (mcdx_worksheet)."""

import zipfile

import pytest
from lxml import etree

from conftest import SAMPLE, canonical, read_zip, regions_by_id
from mcdx_regions import RepackError
from mcdx_utils import MATH_NS, WS_NS
from mcdx_worksheet import Worksheet

WORKSHEET = "mathcad/worksheet.xml"
F_DEF = "f(x) := 1 / sqrt(2 * π) * e^(-(x^2 / 2))"


def _ids(region):
    return [(e.text, dict(e.attrib)) for e in region.iter(f"{{{MATH_NS}}}id")]


def _saved(ws, tmp_path, name="out.mcdx"):
    out = tmp_path / name
    ws.save(str(out))
    return read_zip(str(out))


def _layout(worksheet_xml):
    root = etree.fromstring(worksheet_xml)
    tag = f"{{{WS_NS}}}region"
    top = [r.get("region-id") for r in root.find(f"{{{WS_NS}}}regions")]
    parents = {
        r.get("region-id"): next((a.get("region-id") for a in r.iterancestors(tag)), None)
        for r in root.iter(tag)
    }
    return top, parents


def test_open_lists_regions():
    ws = Worksheet.open(SAMPLE)
    regions = ws.regions()
    assert len(regions) == 27
    assert all("original_xml" not in r for r in regions)
    assert ws.region("11")["math_string"] == "N := [[33.18], [0]]"
    assert ws.region("15")["parent_region_id"] == "14"
    assert not ws.dirty


def test_open_save_unedited_is_identical(tmp_path):
    out = tmp_path / "out.mcdx"
    Worksheet.open(SAMPLE).save(str(out))
    with zipfile.ZipFile(SAMPLE) as a, zipfile.ZipFile(out) as b:
        assert a.namelist() == b.namelist()
        for name in a.namelist():
            assert a.read(name) == b.read(name), name


def test_set_math_changes_only_that_region(tmp_path):
    ws = Worksheet.open(SAMPLE)
    ws.set_math("11", "N := [[33.19], [0]]")
    assert ws.dirty
    original = regions_by_id(read_zip(SAMPLE)[WORKSHEET])
    saved = _saved(ws, tmp_path)
    assert list(read_zip(SAMPLE)) == list(saved)  # entry order kept
    edited = regions_by_id(saved[WORKSHEET])
    for rid in original:
        if rid != "11":
            assert canonical(original[rid]) == canonical(edited[rid]), rid
    assert ws.region("11")["math_string"] == "N := [[33.19], [0]]"
    assert b"ns0:" not in saved[WORKSHEET] and b"<ws:" not in saved[WORKSHEET]


def test_set_math_twice_keeps_labels(tmp_path):
    ws = Worksheet.open(SAMPLE)
    ws.set_math("1", F_DEF.replace("/ 2))", "/ 3))"))
    ws.set_math("1", F_DEF.replace("/ 2))", "/ 4))"))
    before = regions_by_id(read_zip(SAMPLE)[WORKSHEET])["1"]
    after = regions_by_id(_saved(ws, tmp_path)[WORKSHEET])["1"]
    assert _ids(after) == _ids(before)


def test_set_math_invalid_raises_and_leaves_region():
    ws = Worksheet.open(SAMPLE)
    with pytest.raises(RepackError):
        ws.set_math("11", "N := ((")
    assert ws.region("11")["math_string"] == "N := [[33.18], [0]]"
    assert not ws.dirty


def test_set_math_drops_result_ref(tmp_path):
    ws = Worksheet.open(SAMPLE)
    assert ws.region("11")["result_ref"] is not None
    ws.set_math("11", "N := [[33.19], [0]]")
    assert ws.region("11")["result_ref"] is None


def test_set_math_on_text_region_raises():
    ws = Worksheet.open(SAMPLE)
    with pytest.raises(ValueError):
        ws.set_math("0", "x := 1")


def test_unknown_region_raises_keyerror():
    ws = Worksheet.open(SAMPLE)
    for call in (lambda: ws.region("999"), lambda: ws.set_math("999", "x := 1"),
                 lambda: ws.delete("999"), lambda: ws.add_math("x := 1", after="999")):
        with pytest.raises(KeyError):
            call()


def test_add_math_after_nested_goes_top_level(tmp_path):
    ws = Worksheet.open(SAMPLE)
    max_id = max(int(r["region_id"]) for r in ws.regions())
    rid = ws.add_math("z := 5", after="15")
    assert rid == str(max_id + 1)
    top, parents = _layout(_saved(ws, tmp_path)[WORKSHEET])
    assert parents[rid] is None
    assert top[top.index("14") + 1] == rid
    region = ws.region(rid)
    assert region["math_string"] == "z := 5"
    anchor = ws.region("14")["attributes"]
    assert float(region["attributes"]["top"]) > float(anchor["top"])
    assert region["attributes"]["left"] == anchor["left"]


def test_add_math_at_end_and_ids_not_reused():
    ws = Worksheet.open(SAMPLE)
    first = ws.add_math("a := 1")
    ws.delete(first)
    second = ws.add_math("b := 2")
    assert int(second) == int(first) + 1
    assert ws.regions()[-1]["region_id"] == second


def test_add_math_invalid_inserts_nothing():
    ws = Worksheet.open(SAMPLE)
    with pytest.raises(RepackError):
        ws.add_math("a := ((")
    assert len(ws.regions()) == 27 and not ws.dirty


def test_delete_text_region_deletes_nested():
    ws = Worksheet.open(SAMPLE)
    ws.delete("14")
    ids = {r["region_id"] for r in ws.regions()}
    assert not ids & {"14", "15", "16"}
    assert len(ids) == 24


def test_set_text_keeps_nested_regions(tmp_path):
    ws = Worksheet.open(SAMPLE)
    ws.set_text("14", "new text")
    assert ws.region("14")["text"] == "new text"
    top, parents = _layout(_saved(ws, tmp_path)[WORKSHEET])
    assert parents["15"] == "14" and parents["16"] == "14"


def test_save_refuses_overwrite(tmp_path):
    src = tmp_path / "src.mcdx"
    src.write_bytes(open(SAMPLE, "rb").read())
    ws = Worksheet.open(str(src))
    ws.set_math("11", "N := [[33.19], [0]]")
    with pytest.raises(FileExistsError):
        ws.save()
    existing = tmp_path / "existing.mcdx"
    existing.write_bytes(b"keep me")
    with pytest.raises(FileExistsError):
        ws.save(str(existing))
    assert existing.read_bytes() == b"keep me"
    assert ws.save(overwrite=True) == str(src)
    assert Worksheet.open(str(src)).region("11")["math_string"] == "N := [[33.19], [0]]"


def test_open_rejects_non_mcdx(tmp_path):
    text = tmp_path / "x.mcdx"
    text.write_text("not a zip")
    with pytest.raises(ValueError, match="x.mcdx"):
        Worksheet.open(str(text))
    empty = tmp_path / "empty.mcdx"
    with zipfile.ZipFile(empty, "w") as z:
        z.writestr("other.xml", "<a/>")
    with pytest.raises(ValueError, match="worksheet.xml"):
        Worksheet.open(str(empty))


def test_save_uses_normal_file_permissions(tmp_path):
    import os
    out = tmp_path / "new.mcdx"
    Worksheet.open(SAMPLE).save(str(out))
    umask = os.umask(0)
    os.umask(umask)
    assert (out.stat().st_mode & 0o777) == (0o666 & ~umask)


def test_text_is_read_from_xaml_package():
    ws = Worksheet.open(SAMPLE)
    assert ws.region("0")["text"] == "5.57"
    assert ws.region("14")["text"].strip() == "< 0 ->"


def test_delete_inline_math_is_refused():
    """Prime cannot open a worksheet whose text lost an inline math region."""
    ws = Worksheet.open(SAMPLE)
    with pytest.raises(ValueError, match="inline"):
        ws.delete("25")
    assert ws.region("25") and not ws.dirty


def _id_labels(ws, tmp_path, rid):
    out = tmp_path / f"labels-{id(ws)}-{rid}.mcdx"
    ws.save(str(out))
    region = regions_by_id(read_zip(str(out))[WORKSHEET])[rid]
    return [(e.text, e.get("labels")) for e in region.iter(f"{{{MATH_NS}}}id")]


def test_new_definitions_get_prime_default_labels(tmp_path):
    """Prime marks identifiers being defined with labels="*" (checked in Prime 12)."""
    ws = Worksheet.open(SAMPLE)
    f = ws.add_math("g(x) := x + 1")
    w = ws.add_math("W[3] := 5")
    k = ws.add_math("k := g(2)")
    assert _id_labels(ws, tmp_path, f) == [("g", "*"), ("x", "*"), ("x", None)]
    assert _id_labels(ws, tmp_path, w) == [("W", "*")]
    assert _id_labels(ws, tmp_path, k) == [("k", "*"), ("g", None)]


def test_edit_keeps_original_labels_and_labels_new_names(tmp_path):
    ws = Worksheet.open(SAMPLE)
    ws.set_math("11", "M := [[33.18], [0]]")  # renamed: new name gets "*"
    assert _id_labels(ws, tmp_path, "11") == [("M", "*")]
    ws2 = Worksheet.open(SAMPLE)
    ws2.set_math("11", "N := [[1], [0]]")  # same name keeps its original label
    assert _id_labels(ws2, tmp_path, "11") == [("N", "VARIABLE")]


def test_add_text_after_region(tmp_path):
    ws = Worksheet.open(SAMPLE)
    rid = ws.add_text("7) Value at x = 1", after="25")
    assert ws.region(rid)["type"] == "text"
    assert ws.region(rid)["text"] == "7) Value at x = 1"
    parts = _saved(ws, tmp_path)
    top = [r.get("region-id") for r in etree.fromstring(parts[WORKSHEET]).find(f"{{{WS_NS}}}regions")]
    assert top[top.index("24") + 1] == rid  # after the text region that holds inline math 25
    reopened = Worksheet.open(str(tmp_path / "out.mcdx"))
    assert reopened.region(rid)["text"] == "7) Value at x = 1"


def test_add_text_like_copies_formatting():
    ws = Worksheet.open(SAMPLE)
    rid = ws.add_text("7) Heading", like="21")
    new = ws._find(rid)
    model = ws._find("21")
    fd = f"{{http://schemas.microsoft.com/winfx/2006/xaml/presentation}}FlowDocument"
    new_attrs = dict(new.find(f"{{{WS_NS}}}text").find(fd).attrib)
    assert new_attrs.pop("{http://www.w3.org/XML/1998/namespace}space") == "preserve"
    assert new_attrs == dict(model.find(f"{{{WS_NS}}}text").find(fd).attrib)
    assert new.find(f"{{{WS_NS}}}text").get("is-text-block") == "true"
    assert new.get("width") == model.get("width")
    assert new.get("left") == model.get("left")  # headings line up, whatever region it follows


def test_add_text_like_needs_a_text_region():
    ws = Worksheet.open(SAMPLE)
    with pytest.raises(ValueError, match="not a text region"):
        ws.add_text("x", like="11")


def test_add_text_lines_become_paragraphs():
    ws = Worksheet.open(SAMPLE)
    rid = ws.add_text("first line\nsecond line")
    assert ws.region(rid)["text"] == "first line\nsecond line"


def test_save_to_other_path_works_like_save_as(tmp_path):
    src = tmp_path / "src.mcdx"
    src.write_bytes(open(SAMPLE, "rb").read())
    ws = Worksheet.open(str(src))
    ws.set_math("11", "N := [[1], [2]]")
    out = tmp_path / "out.mcdx"
    ws.save(str(out))
    assert ws.path == str(out)
    ws.set_math("11", "N := [[3], [4]]")
    ws.save(overwrite=True)  # goes to out.mcdx now, never back to the source
    assert Worksheet.open(str(out)).region("11")["math_string"] == "N := [[3], [4]]"
    assert src.read_bytes() == open(SAMPLE, "rb").read()


def test_own_function_named_like_a_keyword_gets_no_keyword_label(tmp_path):
    """root, find, ... are Prime keywords, but a worksheet may define its own
    function by that name; calls to it must resolve to the definition."""
    from mcdx_utils import MATH_NS
    ws = Worksheet.new(str(tmp_path / "k.mcdx"))
    a = ws.add_math("find(x) := x + 1")
    b = ws.add_math("find(2) =", after=a)
    c = ws.add_math("root(x^2 - 2, x, 0, 2) =", after=b)
    head = lambda rid: next(ws._find(rid).iter(f"{{{MATH_NS}}}apply"))[0]
    assert head(b).get("labels") is None
    assert head(c).get("labels") == "KEYWORD"
    ws.set_math(c, "find(5) =")
    assert head(c).get("labels") is None
