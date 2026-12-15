"""Tests for the MCP server (mcdx_mcp), driven in-process through mcp.Client."""

import shutil

import pytest

pytest.importorskip("mcp")

from mcp import Client  # noqa: E402

import mcdx_mcp  # noqa: E402
from conftest import SAMPLE  # noqa: E402
from mcdx_worksheet import Worksheet  # noqa: E402

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def sheet(tmp_path):
    path = tmp_path / "sheet.mcdx"
    shutil.copyfile(SAMPLE, path)
    mcdx_mcp.SESSIONS.clear()
    return str(path)


async def call(name, **args):
    async with Client(mcdx_mcp.server) as client:
        return await client.call_tool(name, args)


def _error_text(result):
    return " ".join(getattr(c, "text", "") for c in result.content)


async def test_tools_are_listed():
    async with Client(mcdx_mcp.server) as client:
        names = {t.name for t in (await client.list_tools()).tools}
    assert {"open_worksheet", "list_regions", "read_region", "edit_math", "edit_text", "add_math",
            "delete_region", "check_math", "notation_help", "save_worksheet", "close_worksheet",
            "add_text", "validate_worksheet", "new_worksheet"} <= names


async def test_open_list_read(sheet):
    opened = await call("open_worksheet", path=sheet)
    assert opened.structured_content["regions"] == 27
    listed = (await call("list_regions", path=sheet)).structured_content["regions"]
    ws = Worksheet.open(sheet)
    assert {"id": "11", "type": "math", "parent_id": None, "content": ws.region("11")["math_string"]} in listed
    assert {"id": "15", "type": "math", "parent_id": "14", "content": ws.region("15")["math_string"]} in listed
    region = (await call("read_region", path=sheet, region_id="0")).structured_content
    assert region["text"] == "5.57"


async def test_edit_and_save_roundtrip(sheet, tmp_path):
    assert not (await call("edit_math", path=sheet, region_id="11", math="N := [[1], [2]]")).is_error
    added = (await call("add_math", path=sheet, math="z := 5", after="11")).structured_content
    out = str(tmp_path / "out.mcdx")
    saved = (await call("save_worksheet", path=sheet, out_path=out)).structured_content
    assert saved["saved_to"] == out
    ws = Worksheet.open(out)
    assert ws.region("11")["math_string"] == "N := [[1], [2]]"
    assert ws.region(added["region_id"])["math_string"] == "z := 5"


async def test_save_without_overwrite_refuses(sheet):
    await call("edit_math", path=sheet, region_id="11", math="N := [[1], [2]]")
    result = await call("save_worksheet", path=sheet)
    assert result.is_error and "overwrite" in _error_text(result)
    assert not (await call("save_worksheet", path=sheet, overwrite=True)).is_error
    assert Worksheet.open(sheet).region("11")["math_string"] == "N := [[1], [2]]"


async def test_bad_math_returns_tool_error(sheet):
    result = await call("edit_math", path=sheet, region_id="11", math="N := ((")
    assert result.is_error and "cannot parse" in _error_text(result)


async def test_unknown_region_tool_error(sheet):
    result = await call("read_region", path=sheet, region_id="999")
    assert result.is_error and "999" in _error_text(result)


async def test_missing_file_tool_error(tmp_path):
    result = await call("open_worksheet", path=str(tmp_path / "nope.mcdx"))
    assert result.is_error


async def test_check_math():
    ok = (await call("check_math", math="f(x) := x^2 + 1")).structured_content
    assert ok == {"ok": True, "error": None, "normalized": "f(x) := x^2 + 1"}
    bad = (await call("check_math", math="f(x) := ((")).structured_content
    assert bad["ok"] is False and bad["error"]


async def test_close_refuses_unsaved_changes(sheet):
    await call("edit_math", path=sheet, region_id="11", math="N := [[1], [2]]")
    result = await call("close_worksheet", path=sheet)
    assert result.is_error and "unsaved" in _error_text(result)
    assert not (await call("close_worksheet", path=sheet, discard=True)).is_error
    # reopened from disk: the discarded edit is gone
    region = (await call("read_region", path=sheet, region_id="11")).structured_content
    assert region["math_string"] == "N := [[33.18], [0]]"


async def test_stdio_server_answers(sheet):
    """The installed mcdx-mcp command speaks MCP over stdio."""
    import os
    import sys

    from mcp import StdioServerParameters

    exe = os.path.join(os.path.dirname(sys.executable), "mcdx-mcp")
    if not os.path.exists(exe):
        pytest.skip("mcdx-mcp not installed (pip install -e .[mcp])")
    # started outside the repo, as an MCP client would: every module must be installed
    async with Client(StdioServerParameters(command=exe, cwd=os.path.dirname(sheet))) as client:
        result = await client.call_tool("list_regions", {"path": sheet})
        names = {t.name for t in (await client.list_tools()).tools}
    assert len(result.structured_content["regions"]) == 27
    assert {"validate_worksheet", "verify_in_prime"} <= names


@pytest.mark.prime
async def test_verify_in_prime(sheet):
    import os

    import prime_check
    if os.environ.get("MCDX_PRIME") != "1" or not prime_check.prime_available():
        pytest.skip("set MCDX_PRIME=1 and install Mathcad Prime under Wine")
    await call("edit_math", path=sheet, region_id="11", math="N := [[1], [2]]")
    await call("add_math", path=sheet, math="z := N[1] + 1", after="11")
    result = (await call("verify_in_prime", path=sheet)).structured_content
    assert result["loaded"] is True, result
    assert result["changed_by_prime"] == []  # Prime keeps our encoding, labels included
    assert result["math_regions_checked"] == 16  # 15 math regions + the new one
    assert result["pending"] == 0


@pytest.mark.prime
async def test_verify_in_prime_returns_results(sheet):
    import os

    import prime_check
    if os.environ.get("MCDX_PRIME") != "1" or not prime_check.prime_available():
        pytest.skip("set MCDX_PRIME=1 and install Mathcad Prime under Wine")
    a = (await call("add_math", path=sheet, math="L := 3 * 2")).structured_content["region_id"]
    b = (await call("add_math", path=sheet, math="L + 1 =", after=a)).structured_content["region_id"]
    c = (await call("add_math", path=sheet, math="q =", after=b)).structured_content["region_id"]
    result = (await call("verify_in_prime", path=sheet)).structured_content
    results = {r["region_id"]: r for r in result["results"]}
    assert results[b] == {"region_id": b, "math": "L + 1 =", "value": "7", "symbolic": None, "error": None}
    assert results[c]["value"] is None and "undefined" in results[c]["error"]
    assert results["16"]["value"] == "[[0], [0.3989422804014327]]"  # existing evaluation, recalculated
    assert a not in results  # a definition has no value


# -- schema validation (needs Prime's Ptc.Core.dll) ---------------------------

def _has_schemas():
    from mcdx_schema import find_core_dll
    return find_core_dll() is not None


needs_schemas = pytest.mark.skipif(not _has_schemas(), reason="no Mathcad Prime Ptc.Core.dll found")


@needs_schemas
async def test_validate_worksheet(sheet, tmp_path):
    await call("add_math", path=sheet, math="z := 2π", after="11")
    assert (await call("validate_worksheet", path=sheet)).structured_content == {"valid": True, "issues": []}
    from conftest import add_bogus_element, modified_sample
    bad = modified_sample(tmp_path / "bad.mcdx", add_bogus_element)
    result = (await call("validate_worksheet", path=bad)).structured_content
    assert result["valid"] is False
    assert result["issues"][0]["part"] == "mathcad/worksheet.xml"
    assert any("bogus" in i["message"] for i in result["issues"])


@needs_schemas
async def test_save_reports_schema_issues(sheet, tmp_path):
    await call("edit_math", path=sheet, region_id="11", math="N := [[1], [2]]")
    saved = (await call("save_worksheet", path=sheet, out_path=str(tmp_path / "ok.mcdx"))).structured_content
    assert saved["schema_issues"] == []
    from conftest import add_bogus_element, modified_sample
    bad = modified_sample(tmp_path / "bad.mcdx", add_bogus_element)
    saved = (await call("save_worksheet", path=bad, out_path=str(tmp_path / "bad-out.mcdx"))).structured_content
    assert saved["saved_to"].endswith("bad-out.mcdx")  # still written, but flagged
    assert any("bogus" in issue for issue in saved["schema_issues"])


async def test_validate_without_prime(sheet, tmp_path, monkeypatch):
    monkeypatch.setenv("MCDX_PTC_CORE", str(tmp_path / "missing" / "Ptc.Core.dll"))
    result = await call("validate_worksheet", path=sheet)
    assert result.is_error and "MCDX_PTC_CORE" in _error_text(result)
    saved = (await call("save_worksheet", path=sheet, out_path=str(tmp_path / "o.mcdx"))).structured_content
    assert saved["schema_issues"] is None  # not checked


async def test_add_text(sheet):
    added = (await call("add_text", path=sheet, text="7) Value at x = 1", after="25", like="21")).structured_content
    assert added["region"] == {"id": added["region_id"], "type": "text", "parent_id": None,
                               "content": "7) Value at x = 1"}
    bad = await call("add_text", path=sheet, text="x", like="11")
    assert bad.is_error and "not a text region" in _error_text(bad)


async def test_save_as_moves_the_session(sheet, tmp_path):
    original = open(sheet, "rb").read()
    await call("edit_math", path=sheet, region_id="11", math="N := [[1], [2]]")
    out = str(tmp_path / "out.mcdx")
    saved = (await call("save_worksheet", path=sheet, out_path=out)).structured_content
    assert saved["saved_to"] == out
    assert out in mcdx_mcp.SESSIONS and sheet not in mcdx_mcp.SESSIONS
    # the original is untouched and reopens from disk without the edit
    assert (await call("read_region", path=sheet, region_id="11")).structured_content["math_string"] \
        == "N := [[33.18], [0]]"
    assert open(sheet, "rb").read() == original
    assert (await call("read_region", path=out, region_id="11")).structured_content["math_string"] \
        == "N := [[1], [2]]"


@pytest.mark.prime
async def test_verify_in_prime_symbolic_and_keyword_forms(sheet):
    """Forms found in real worksheets: Prime keeps our encoding and only fills
    in symbolic results, which come back in results[].symbolic."""
    import os

    import prime_check
    if os.environ.get("MCDX_PRIME") != "1" or not prime_check.prime_available():
        pytest.skip("set MCDX_PRIME=1 and install Mathcad Prime under Wine")
    prev, ids = "25", {}
    for text in ["s(t) := integral(t^2, t, 0, t) ->", "x^2 = 2 | solve x, float 3 ->", "h(t) := t^2 - 2",
                 "root(h(t), t, 0, 3) =", "t.max := 4", "t.max * 2 =", "g(a, b) := a + b", "g(2, 3) ="]:
        prev = (await call("add_math", path=sheet, math=text, after=prev)).structured_content["region_id"]
        ids[text] = prev
    result = (await call("verify_in_prime", path=sheet)).structured_content
    assert result["changed_by_prime"] == []
    results = {r["region_id"]: r for r in result["results"]}
    integral = results[ids["s(t) := integral(t^2, t, 0, t) ->"]]
    assert integral["symbolic"] and "t^3" in integral["symbolic"]
    assert results[ids["x^2 = 2 | solve x, float 3 ->"]]["symbolic"] == "[[1.41], [-1.41]]"
    assert results[ids["root(h(t), t, 0, 3) ="]]["value"].startswith("1.414")
    assert results[ids["t.max * 2 ="]]["value"] == "8"
    assert results[ids["g(2, 3) ="]]["value"] == "5"


async def test_new_worksheet_from_script(tmp_path):
    mcdx_mcp.SESSIONS.clear()
    path = str(tmp_path / "new.mcdx")
    opened = (await call("new_worksheet", path=path, script='" Free fall\ng := 9.81\ng * 2 =')).structured_content
    assert opened == {"path": path, "regions": 3, "dirty": True}
    assert not (tmp_path / "new.mcdx").exists()
    regions = (await call("list_regions", path=path)).structured_content["regions"]
    assert [(r["type"], r["content"]) for r in regions] == [("text", "Free fall"), ("math", "g := 9.81"),
                                                             ("math", "g * 2 =")]
    await call("add_math", path=path, math="g / 2 =")
    saved = (await call("save_worksheet", path=path)).structured_content
    assert saved["saved_to"] == path
    assert [r["math_string"] for r in Worksheet.open(path).regions()[1:]] == ["g := 9.81", "g * 2 =", "g / 2 ="]


async def test_new_worksheet_empty(tmp_path):
    mcdx_mcp.SESSIONS.clear()
    path = str(tmp_path / "empty.mcdx")
    assert (await call("new_worksheet", path=path)).structured_content["regions"] == 0
    await call("save_worksheet", path=path)
    assert Worksheet.open(path).regions() == []


async def test_new_worksheet_refuses_existing_or_open(sheet, tmp_path):
    result = await call("new_worksheet", path=sheet)
    assert result.is_error and "already exists" in _error_text(result)
    replaced = await call("new_worksheet", path=sheet, overwrite=True)
    assert not replaced.is_error
    result = await call("new_worksheet", path=sheet, overwrite=True)
    assert result.is_error and "already open" in _error_text(result)
    result = await call("save_worksheet", path=sheet)
    assert result.is_error and "already exists" in _error_text(result)  # still needs overwrite
    await call("save_worksheet", path=sheet, overwrite=True)
    assert Worksheet.open(sheet).regions() == []


async def test_new_worksheet_bad_script(tmp_path):
    mcdx_mcp.SESSIONS.clear()
    path = str(tmp_path / "bad.mcdx")
    result = await call("new_worksheet", path=path, script="a := 1\nb := := 2")
    assert result.is_error and "line 2:" in _error_text(result)
    assert path not in mcdx_mcp.SESSIONS


@pytest.mark.prime
async def test_units_ranges_programs_in_prime(tmp_path):
    """A worksheet written in the notation alone: Prime keeps every region as
    written and calculates what the notation says."""
    import os

    import prime_check
    if os.environ.get("MCDX_PRIME") != "1" or not prime_check.prime_available():
        pytest.skip("set MCDX_PRIME=1 and install Mathcad Prime under Wine")
    mcdx_mcp.SESSIONS.clear()
    path = str(tmp_path / "programs.mcdx")
    script = "\n".join([
        "s := 5km", "t := 20min", "s / t =", "s / t = _ km/hr", "m := 3kg", "m * g =",
        "j := 0, 0.5..2", "j =",
        "f(x) := {if x > 0 {x} else {-x}}", "f(-3) =",
        "sum(n) := {t ← 0; for k ∈ 1..n {t ← t + k}; t}", "sum(4) =",
        "w(n) := {k ← 0; while k * k < n {k ← k + 1}; k}", "w(10) =",
        "b(n) := {t ← 0; for k ∈ 1..10 {if k > n {break}; t ← t + k}; t}", "b(3) =",
        "e(x) := {try {1 / x} catch {5}}", "e(0) =",
        "inside(x) := {if x ≥ 0 ∧ x ≤ 1 ∨ ¬(x ≠ 5) {1} else {0}}", "inside(5) =",
        'h(x) := {if x < 0 {error("negative")}; sqrt(x)}', "h(-1) =",
    ])
    await call("new_worksheet", path=path, script=script)
    result = (await call("verify_in_prime", path=path)).structured_content
    assert result["loaded"] and result["pending"] == 0, result
    assert result["changed_by_prime"] == []
    values = {r["math"]: r["value"] or r["error"] for r in result["results"]}
    assert values == {
        "s / t =": "4.166666666666667 m/s", "s / t = _ km / hr": "15", "m * g =": "29.41995 N",
        "j =": "[[0], [0.5], [1], [1.5], [2]]", "f(-3) =": "3", "sum(4) =": "10", "w(10) =": "4",
        "b(3) =": "6", "e(0) =": "5", "inside(5) =": "1", "h(-1) =": "negative",
    }


@pytest.mark.prime
async def test_verify_in_prime_compares_text(sheet):
    import os

    import prime_check
    if os.environ.get("MCDX_PRIME") != "1" or not prime_check.prime_available():
        pytest.skip("set MCDX_PRIME=1 and install Mathcad Prime under Wine")
    await call("edit_text", path=sheet, region_id="0", text="Normal distribution")
    await call("add_text", path=sheet, text="note one\nnote two", after="11")
    result = (await call("verify_in_prime", path=sheet)).structured_content
    assert result["loaded"] and result["changed_by_prime"] == [], result["changed_by_prime"]
