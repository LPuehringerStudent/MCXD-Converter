"""Tests for the mcdx command line (mcdx_cli)."""

import json
import zipfile

import pytest
from lxml import etree

from conftest import SAMPLE, add_bogus_element, modified_sample
from mcdx_cli import coverage, main
from mcdx_schema import find_core_dll
from mcdx_utils import MATH_NS, WS_NS
from mcdx_worksheet import Worksheet


def test_show_lists_all_regions(capsys):
    assert main(["show", SAMPLE]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 27
    ws = Worksheet.open(SAMPLE)
    assert f"[11] math: {ws.region('11')['math_string']}" in lines
    assert "[0] text: 5.57" in lines
    assert f"  [15] math: {ws.region('15')['math_string']}" in lines  # nested: indented


def _with_unknown_construct(tmp_path):
    """The sample with region 11's math replaced by an operator the notation
    doesn't know, so coverage has a guaranteed failure."""
    out = tmp_path / "unknown.mcdx"
    with zipfile.ZipFile(SAMPLE) as src, zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "mathcad/worksheet.xml":
                root = etree.fromstring(data)
                math = next(r for r in root.iter(f"{{{WS_NS}}}region") if r.get("region-id") == "11")[0]
                math.remove(math[0])
                math.append(etree.fromstring(
                    f'<ml:apply xmlns:ml="{MATH_NS}"><ml:frobnicate/><ml:real>1</ml:real></ml:apply>'))
                data = etree.tostring(root)
            dst.writestr(info, data)
    return str(out)


def test_stats_counts_sample():
    report = coverage([SAMPLE])
    assert report["files"] == 1
    assert report["math_regions"] == 15
    assert report["roundtrip"] + len(report["failures"]) == 15


def test_stats_reports_failures(tmp_path):
    report = coverage([_with_unknown_construct(tmp_path)])
    failure = next(f for f in report["failures"] if f["region_id"] == "11")
    assert {"file", "region_id", "math_string", "reason"} <= set(failure)
    assert report["unsupported_tags"]["frobnicate"] == 1


def test_stats_json_is_valid_json(capsys):
    assert main(["stats", "--json", SAMPLE]) == 0
    assert json.loads(capsys.readouterr().out)["math_regions"] == 15


def test_stats_text_summary(capsys):
    assert main(["stats", SAMPLE]) == 0
    assert "/15 math regions round-trip" in capsys.readouterr().out


def test_unpack_repack_via_cli(tmp_path):
    out_dir = tmp_path / "u"
    assert main(["unpack", SAMPLE, str(out_dir)]) == 0
    assert main(["repack", str(out_dir), str(tmp_path / "r.mcdx")]) == 0
    assert (tmp_path / "r.mcdx").read_bytes()[:2] == b"PK"


def test_cli_bad_file_exits_1(tmp_path, capsys):
    bad = tmp_path / "bad.mcdx"
    bad.write_text("nope")
    assert main(["show", str(bad)]) == 1
    assert "not a Mathcad Prime" in capsys.readouterr().err
    assert main(["show", str(tmp_path / "missing.mcdx")]) == 1


# -- validate (needs Prime's Ptc.Core.dll for the schemas) --------------------

needs_schemas = pytest.mark.skipif(find_core_dll() is None, reason="no Mathcad Prime Ptc.Core.dll found")


@needs_schemas
def test_validate_valid_file(capsys):
    assert main(["validate", SAMPLE]) == 0
    assert capsys.readouterr().out.strip() == f"{SAMPLE}: valid"


@needs_schemas
def test_validate_reports_issues(tmp_path, capsys):
    bad = modified_sample(tmp_path / "bad.mcdx", add_bogus_element)
    assert main(["validate", SAMPLE, bad]) == 1
    out = capsys.readouterr().out
    assert f"{SAMPLE}: valid" in out
    assert f"{bad}: mathcad/worksheet.xml:" in out and "bogus" in out


def test_validate_without_prime(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MCDX_PTC_CORE", str(tmp_path / "missing" / "Ptc.Core.dll"))
    assert main(["validate", SAMPLE]) == 2
    assert "MCDX_PTC_CORE" in capsys.readouterr().err


@needs_schemas
def test_repack_warns_about_invalid_output(tmp_path, capsys):
    bad = modified_sample(tmp_path / "bad.mcdx", add_bogus_element)
    assert main(["unpack", bad, str(tmp_path / "u")]) == 0
    assert main(["repack", str(tmp_path / "u"), str(tmp_path / "out.mcdx")]) == 0
    err = capsys.readouterr().err
    assert "does not match Prime's schema" in err and "bogus" in err


@needs_schemas
def test_repack_of_valid_input_is_quiet(tmp_path, capsys):
    assert main(["unpack", SAMPLE, str(tmp_path / "u")]) == 0
    assert main(["repack", str(tmp_path / "u"), str(tmp_path / "out.mcdx")]) == 0
    assert "schema" not in capsys.readouterr().err
