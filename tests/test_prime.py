"""End-to-end checks in a real Mathcad Prime under Wine.

Opt-in: run with ``MCDX_PRIME=1 python -m pytest -m prime``. Prime must be
installed (see prime_check.py for configuration); running is slow.
"""

import os

import pytest
import yaml

from conftest import SAMPLE, repack, unpack
from prime_check import check_in_prime, math_by_region, prime_available

pytestmark = [
    pytest.mark.prime,
    pytest.mark.skipif(
        os.environ.get("MCDX_PRIME") != "1" or not prime_available(),
        reason="set MCDX_PRIME=1 and install Mathcad Prime under Wine",
    ),
]


@pytest.fixture(scope="module")
def prime_original(tmp_path_factory):
    """Prime's own re-save of the untouched sample: the reference."""
    result = check_in_prime(SAMPLE, keep_dir=str(tmp_path_factory.mktemp("orig")))
    assert result.loaded, result.log
    return result


def test_sample_loads_in_prime(prime_original):
    assert prime_original.saved
    assert len(math_by_region(prime_original.resaved_path)) == len(math_by_region(SAMPLE))


def test_edited_worksheet_loads_and_keeps_other_math(prime_original, tmp_path):
    out_dir = tmp_path / "unpacked"
    assert unpack(SAMPLE, str(out_dir)) == 0
    with open(out_dir / "worksheet.yaml", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    edited = next(r for r in data["regions"] if r.get("math_string") == "N := [[33.18], [0]]")
    edited["math_string"] = "N := [[33.19], [0]]"
    with open(out_dir / "worksheet.yaml", "w", encoding="utf-8") as f:
        yaml.dump(data, f, allow_unicode=True, sort_keys=False)
    ours = tmp_path / "edited.mcdx"
    assert repack(str(out_dir), str(ours)) == 0

    result = check_in_prime(str(ours), keep_dir=str(tmp_path / "prime"))
    assert result.loaded and result.saved, result.log

    reference = math_by_region(prime_original.resaved_path)
    resaved = math_by_region(result.resaved_path)
    assert sorted(resaved) == sorted(reference)
    rid = str(edited["region_id"])
    for key in reference:
        if key != rid:
            assert resaved[key] == reference[key], f"Prime changed region {key}"
    assert b"33.19" in resaved[rid]


def test_broken_file_reports_not_loaded(tmp_path):
    """A worksheet Prime refuses must come back as loaded=False with a reason."""
    import zipfile
    broken = tmp_path / "broken.mcdx"
    with zipfile.ZipFile(SAMPLE) as src, zipfile.ZipFile(broken, "w") as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "mathcad/worksheet.xml":
                data = data[: len(data) // 2]  # truncated XML
            dst.writestr(info, data)
    result = check_in_prime(str(broken), keep_dir=str(tmp_path / "prime"))
    assert not result.loaded
    assert result.error


def test_added_text_regions_survive_prime(tmp_path):
    """New text regions (no XAML package of their own) load in Prime and keep
    their text, both plain and formatted like an existing heading."""
    from mcdx_worksheet import Worksheet
    ws = Worksheet.open(SAMPLE)
    heading = ws.add_text("7) Value at x = 1", after="25", like="21")
    note = ws.add_text("plain note\nsecond line", after=heading)
    ws.add_math("y1 := f(1)", after=note)
    ours = tmp_path / "text.mcdx"
    ws.save(str(ours))

    result = check_in_prime(str(ours), keep_dir=str(tmp_path / "prime"))
    assert result.loaded and result.saved, result.log
    texts = [r.get("text") for r in Worksheet.open(result.resaved_path).regions() if r["type"] == "text"]
    assert "7) Value at x = 1" in texts
    assert "plain note\nsecond line" in texts


def test_new_worksheet_calculates_in_prime(tmp_path):
    """A worksheet built from nothing loads, calculates, and its regions don't
    overlap once Prime has rendered them at their real sizes."""
    from lxml import etree
    import zipfile
    from mcdx_results import results_by_region
    from mcdx_script import worksheet_from_script
    from mcdx_utils import WS_NS
    ws = worksheet_from_script(
        '" Free fall\n" no air resistance\ng := 9.81\nM := [[1, 2], [3, 4], [5, 6]]\n'
        "h(t) := {g * t^2} / 2\nh(3) =\nM * 2 =\nd(t) := derivative(h(t), t)\nd(2) =\n",
        str(tmp_path / "new.mcdx"))
    ws.save()
    result = check_in_prime(ws.path, keep_dir=str(tmp_path / "prime"))
    assert result.loaded and result.saved and result.pending == 0, result.log
    values = {r.value for r in results_by_region(result.resaved_path).values() if r.value}
    assert {"44.145", "[[2, 4], [6, 8], [10, 12]]"} <= values
    assert any(v.startswith("19.62") for v in values)
    root = etree.fromstring(zipfile.ZipFile(result.resaved_path).read("mathcad/worksheet.xml"))
    boxes = [(float(r.get("top")), float(r.get("actualHeight"))) for r in root.find(f"{{{WS_NS}}}regions")]
    assert len(boxes) == 8
    for (top, height), (next_top, _h) in zip(boxes, boxes[1:]):
        assert next_top >= top + height - 1, boxes


def _package_document(path, text_contains):
    """Prime's saved XAML (Document.xaml) of the text region containing a string."""
    import io
    import re
    import zipfile
    from lxml import etree
    from mcdx_utils import WS_NS
    z = zipfile.ZipFile(path)
    rels = z.read("mathcad/_rels/worksheet.xml.rels").decode()
    for text in etree.fromstring(z.read("mathcad/worksheet.xml")).iter(f"{{{WS_NS}}}text"):
        target = re.search(rf'Target="/([^"]+)" Id="{text.get("item-idref")}"', rels)
        if target:
            xaml = zipfile.ZipFile(io.BytesIO(z.read(target.group(1)))).read("Xaml/Document.xaml").decode("utf-8-sig")
            if text_contains in xaml:
                return xaml
    return None


def test_text_edit_keeps_formatting_in_prime(tmp_path):
    """Bold and italic words stay formatted when other words of the text are
    edited, and Prime keeps the region (it drops it when the placeholder has
    the style="Normal" its own packages carry)."""
    from lxml import etree
    from mcdx_utils import WS_NS, XAML_NS
    from mcdx_worksheet import Worksheet
    ws = Worksheet.open(SAMPLE)
    ws.set_text("0", "placeholder")
    fd = ws._find("0").find(f"{{{WS_NS}}}text").find(f"{{{XAML_NS}}}FlowDocument")
    for child in list(fd):
        fd.remove(child)
    para = etree.SubElement(fd, f"{{{XAML_NS}}}Paragraph")
    etree.SubElement(para, f"{{{XAML_NS}}}Run", FontWeight="Bold").text = "Result"
    etree.SubElement(para, f"{{{XAML_NS}}}Run").text = ": the value is "
    etree.SubElement(etree.SubElement(para, f"{{{XAML_NS}}}Italic"), f"{{{XAML_NS}}}Run").text = "small"
    ws.save(str(tmp_path / "formatted.mcdx"))
    first = check_in_prime(str(tmp_path / "formatted.mcdx"), keep_dir=str(tmp_path / "p1"))
    assert first.loaded, first.log

    ws = Worksheet.open(first.resaved_path)  # now the formatting is in Prime's own package
    region = next(r for r in ws.regions() if r.get("text", "").startswith("Result"))
    ws.set_text(region["region_id"], "Result: the value is tiny\nA second line")
    ws.save(str(tmp_path / "edited.mcdx"))
    second = check_in_prime(str(tmp_path / "edited.mcdx"), keep_dir=str(tmp_path / "p2"))
    assert second.loaded, second.log
    texts = [r.get("text") for r in Worksheet.open(second.resaved_path).regions() if r["type"] == "text"]
    assert "Result: the value is tiny\nA second line" in texts
    xaml = _package_document(second.resaved_path, "tiny")
    assert 'FontWeight="Bold">Result</Run>' in xaml
    assert '<Italic FontStyle="Italic"><Run style="Normal">tiny</Run></Italic>' in xaml
    assert ">: the value is </Run>" in xaml
