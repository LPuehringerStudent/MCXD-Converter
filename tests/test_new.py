"""New worksheets: the blank package, sizes of new regions, scripts and ``mcdx new``."""

import io
import statistics
import zipfile

import pytest
from lxml import etree

from conftest import SAMPLE
from mcdx_blank import blank_package
from mcdx_cli import main
from mcdx_layout import math_size, value_heights
from mcdx_regions import RepackError
from mcdx_schema import find_core_dll, validate_package
from mcdx_script import parse_script, worksheet_from_script, worksheet_to_script
from mcdx_utils import WS_NS
from mcdx_worksheet import GRID, Worksheet

needs_schemas = pytest.mark.skipif(find_core_dll() is None, reason="no Mathcad Prime Ptc.Core.dll found")

SCRIPT = '''" Free fall
" (no air resistance)
g := 9.81
h(t) := g * t^2 / 2

" Height after 3 s
h(3) =
# comment
'''


@pytest.fixture(autouse=True)
def cache_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))


def _geometry(ws: Worksheet):
    """(top, actualHeight) of each top-level region."""
    root = etree.fromstring(zipfile.ZipFile(io.BytesIO(ws.to_bytes())).read("mathcad/worksheet.xml"))
    return [(float(r.get("top")), float(r.get("actualHeight"))) for r in root.find(f"{{{WS_NS}}}regions")]


# -- blank package ------------------------------------------------------------

@needs_schemas
def test_blank_package_matches_primes_schemas():
    assert validate_package(blank_package()) == []


def test_new_worksheet_is_empty_and_unsaved(tmp_path):
    path = tmp_path / "new.mcdx"
    ws = Worksheet.new(str(path))
    assert ws.regions() == [] and ws.dirty
    assert not path.exists()  # nothing written before save
    ws.save()
    assert not ws.dirty
    assert Worksheet.open(str(path)).regions() == []


@needs_schemas
def test_new_worksheet_with_regions_is_valid(tmp_path):
    ws = worksheet_from_script(SCRIPT, str(tmp_path / "s.mcdx"))
    assert validate_package(ws.to_bytes()) == []


# -- layout of new regions ----------------------------------------------------

def test_new_regions_stack_on_the_grid_without_overlap(tmp_path):
    ws = Worksheet.new(str(tmp_path / "n.mcdx"))
    last = ws.add_text("Title")
    for text in ["M := [[1, 2], [3, 4], [5, 6]]", "f(x) := {x^2} / {2 + x}", "g := 1"]:
        last = ws.add_math(text, after=last)
    geometry = _geometry(ws)
    assert geometry[0][0] == pytest.approx(GRID)
    for (top, height), (next_top, _h) in zip(geometry, geometry[1:]):
        assert next_top >= top + height
        assert (next_top / GRID) == pytest.approx(round(next_top / GRID))


def test_taller_math_gets_a_taller_estimate():
    from math_notation import string_to_mathml
    line = math_size(string_to_mathml("a := 1"))[1]
    fraction = math_size(string_to_mathml("a := {x + 1} / {x - 1}"))[1]
    matrix = math_size(string_to_mathml("a := [[1], [2], [3], [4]]"))[1]
    assert line < fraction < matrix


def test_evaluation_is_as_tall_as_the_matrix_it_shows(tmp_path):
    ws = Worksheet.new(str(tmp_path / "n.mcdx"))
    a = ws.add_math("M := [[1, 2], [3, 4], [5, 6], [7, 8]]")
    ws.add_math("M * 2 =", after=a)
    (_, matrix), (_, evaluation) = _geometry(ws)
    assert evaluation == matrix


def test_size_estimates_are_close_to_primes():
    """On the sample, the estimate is within a few pixels of what Prime rendered."""
    root = etree.fromstring(zipfile.ZipFile(SAMPLE).read("mathcad/worksheet.xml"))
    maths = [r for r in root.iter(f"{{{WS_NS}}}region") if r.find(f"{{{WS_NS}}}math") is not None]
    values = value_heights(r.find(f"{{{WS_NS}}}math")[0] for r in maths)
    errors = [math_size(r.find(f"{{{WS_NS}}}math")[0], values)[1] - float(r.get("actualHeight")) for r in maths]
    assert statistics.mean(abs(e) for e in errors) < 8
    assert min(errors) > -15  # never far too small: that is what causes overlaps


def test_text_with_a_fixed_width_wraps(tmp_path):
    ws = Worksheet.open(SAMPLE)
    rid = ws.add_text("a long line " * 20, like="22")  # region 22 is 200 wide
    region = next(r for r in ws._root.iter(f"{{{WS_NS}}}region") if r.get("region-id") == rid)
    assert region.get("width") == "200"
    assert float(region.get("actualHeight")) > 3 * 17.7


# -- scripts ------------------------------------------------------------------

def test_parse_script():
    items = parse_script(SCRIPT)
    assert [(i.kind, i.content, i.line) for i in items] == [
        ("text", "Free fall\n(no air resistance)", 1),
        ("math", "g := 9.81", 3),
        ("math", "h(t) := g * t^2 / 2", 4),
        ("text", "Height after 3 s", 6),
        ("math", "h(3) =", 7),
    ]


def test_blank_line_separates_text_regions():
    assert [i.content for i in parse_script('" one\n\n" two\n')] == ["one", "two"]


def test_script_errors_name_every_bad_line(tmp_path):
    with pytest.raises(RepackError) as e:
        worksheet_from_script("a := 1\nb := := 2\nc := 3\nd := )\n", str(tmp_path / "x.mcdx"))
    assert "line 2:" in str(e.value) and "line 4:" in str(e.value)
    assert not (tmp_path / "x.mcdx").exists()


def test_script_round_trip(tmp_path):
    ws = worksheet_from_script(SCRIPT, str(tmp_path / "s.mcdx"))
    expected = '" Free fall\n" (no air resistance)\ng := 9.81\nh(t) := g * t^2 / 2\n" Height after 3 s\nh(3) =\n'
    assert worksheet_to_script(ws) == expected
    assert worksheet_to_script(worksheet_from_script(expected, str(tmp_path / "t.mcdx"))) == expected


def test_script_of_existing_worksheet():
    script = worksheet_to_script(Worksheet.open(SAMPLE))
    assert script.startswith('" 5.57\nf(x) := 1 / sqrt(2π) * e^{-{x^2 / 2}}\n')
    assert "# plot region 26 (not part of a script)" in script


# -- mcdx new / show --script -------------------------------------------------

def test_cli_new_empty(tmp_path, capsys):
    out = tmp_path / "e.mcdx"
    assert main(["new", str(out)]) == 0
    assert "(0 regions)" in capsys.readouterr().out
    assert Worksheet.open(str(out)).regions() == []


def test_cli_new_from_script(tmp_path, capsys):
    script = tmp_path / "s.txt"
    script.write_text(SCRIPT, encoding="utf-8")
    out = tmp_path / "s.mcdx"
    assert main(["new", str(out), "--from", str(script)]) == 0
    assert "(5 regions)" in capsys.readouterr().out
    assert main(["show", "--script", str(out)]) == 0
    assert capsys.readouterr().out.splitlines()[2] == "g := 9.81"


def test_cli_new_from_stdin(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("x := 2\nx * 3 =\n"))
    out = tmp_path / "s.mcdx"
    assert main(["new", str(out), "--from", "-"]) == 0
    assert [r["math_string"] for r in Worksheet.open(str(out)).regions()] == ["x := 2", "x * 3 ="]


def test_cli_new_refuses_existing_file(tmp_path, capsys):
    out = tmp_path / "e.mcdx"
    out.write_bytes(b"keep me")
    assert main(["new", str(out)]) == 1
    assert "already exists" in capsys.readouterr().err
    assert out.read_bytes() == b"keep me"
    assert main(["new", str(out), "--force"]) == 0
    assert Worksheet.open(str(out)).regions() == []


def test_cli_new_bad_script_writes_nothing(tmp_path, capsys):
    script = tmp_path / "s.txt"
    script.write_text("a := 1\nb := := 2\n", encoding="utf-8")
    out = tmp_path / "s.mcdx"
    assert main(["new", str(out), "--from", str(script)]) == 1
    assert "line 2:" in capsys.readouterr().err
    assert not out.exists()


def test_inserting_pushes_the_regions_below_down(tmp_path):
    ws = Worksheet.open(SAMPLE)
    before = {rid: top for rid, top in _tops(ws).items()}
    new = ws.add_text("note one\nnote two", after="11")
    after = _tops(ws)
    new_bottom = after[new] + float(ws._find(new).get("actualHeight"))
    assert after["12"] >= new_bottom  # the next heading moved below the note
    shift = after["12"] - before["12"]
    assert shift / GRID == pytest.approx(round(shift / GRID))  # still on the grid
    assert all(after[r] - before[r] == pytest.approx(shift) for r in before if before[r] > before["11"])
    assert all(after[r] == before[r] for r in before if before[r] <= before["11"])  # above and beside: unchanged


def test_appending_moves_nothing(tmp_path):
    ws = Worksheet.open(SAMPLE)
    before = _tops(ws)
    ws.add_math("z := 1")
    assert {r: t for r, t in _tops(ws).items() if r in before} == before


def _tops(ws):
    root = etree.fromstring(zipfile.ZipFile(io.BytesIO(ws.to_bytes())).read("mathcad/worksheet.xml"))
    return {r.get("region-id"): float(r.get("top")) for r in root.find(f"{{{WS_NS}}}regions")}
