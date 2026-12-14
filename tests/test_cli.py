"""Tests for the mcdx command line (mcdx_cli)."""

import json

from conftest import SAMPLE
from mcdx_cli import coverage, main


def test_show_lists_all_regions(capsys):
    assert main(["show", SAMPLE]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 27
    assert "[11] math: N := [[33.18], [0]]" in lines
    assert "[0] text: 5.57" in lines
    assert "  [15] math: f''(0) -> -sqrt(2) / (2 * sqrt(π))" in lines  # nested: indented


def test_stats_counts_sample():
    report = coverage([SAMPLE])
    assert report["files"] == 1
    assert report["math_regions"] == 15
    assert report["roundtrip"] == 7
    assert len(report["failures"]) == 8
    assert {"file", "region_id", "math_string", "reason"} <= set(report["failures"][0])
    assert report["unsupported_tags"]["scale"] >= 1


def test_stats_json_is_valid_json(capsys):
    assert main(["stats", "--json", SAMPLE]) == 0
    assert json.loads(capsys.readouterr().out)["math_regions"] == 15


def test_stats_text_summary(capsys):
    assert main(["stats", SAMPLE]) == 0
    assert "7/15" in capsys.readouterr().out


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
