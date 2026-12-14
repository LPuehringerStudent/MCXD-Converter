"""Tests for schema validation against the XSDs inside Mathcad Prime's Ptc.Core.dll.

Needs a Mathcad Prime install (set MCDX_PTC_CORE to its Ptc.Core.dll if it is not
found automatically); otherwise the tests that need the schemas are skipped.
"""

import os

import pytest
from lxml import etree

from conftest import SAMPLE, add_bogus_element, modified_sample
from mcdx_schema import SchemaUnavailable, find_core_dll, schema_dir, validate_package
from mcdx_utils import MATH_NS, WS_NS
from mcdx_worksheet import Worksheet

needs_schemas = pytest.mark.skipif(find_core_dll() is None, reason="no Mathcad Prime Ptc.Core.dll found")


@pytest.fixture(autouse=True)
def cache_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))


def _corrupt(tmp_path, change) -> str:
    return modified_sample(tmp_path / "corrupt.mcdx", change)


def _region(root, rid):
    return next(r for r in root.iter(f"{{{WS_NS}}}region") if r.get("region-id") == rid)


@needs_schemas
def test_sample_is_valid():
    assert validate_package(SAMPLE) == []


@needs_schemas
def test_unknown_math_element_is_reported(tmp_path):
    def change(root):
        math = _region(root, "11")[0]
        math.remove(math[0])
        math.append(etree.fromstring(
            f'<ml:apply xmlns:ml="{MATH_NS}"><ml:frobnicate/><ml:real>1</ml:real></ml:apply>'))

    issues = validate_package(_corrupt(tmp_path, change))
    assert issues, "an unknown math element must not validate"
    assert all(i.part == "mathcad/worksheet.xml" for i in issues)
    assert any("frobnicate" in i.message for i in issues)
    assert all(i.line > 0 for i in issues)


@needs_schemas
def test_unknown_region_content_is_reported(tmp_path):
    issues = validate_package(_corrupt(tmp_path, add_bogus_element))
    assert any("bogus" in i.message for i in issues)


@needs_schemas
def test_worksheet_edits_are_valid():
    ws = Worksheet.open(SAMPLE)
    math_ids = [r["region_id"] for r in ws.regions() if r["type"] == "math" and not r.get("parent_region_id")]
    text_id = next(r["region_id"] for r in ws.regions() if r["type"] == "text")
    ws.set_math(math_ids[0], ws.region(math_ids[0])["math_string"])
    new = ws.add_math("A := 2π * sqrt(3)", after=math_ids[-1])
    ws.add_math("A =", after=new)
    ws.add_math("g(x, y) := x^2 / y")
    ws.set_text(text_id, "edited text")
    ws.add_text("7) A heading", after=new, like=text_id)
    ws.add_text("plain\nlines")
    assert validate_package(ws.to_bytes()) == []


@needs_schemas
def test_issue_formats_as_part_line_message(tmp_path):
    issues = validate_package(_corrupt(tmp_path, add_bogus_element))
    text = str(issues[0])
    assert text.startswith(f"mathcad/worksheet.xml:{issues[0].line}: ")


@needs_schemas
def test_schemas_are_extracted_once():
    first = schema_dir()
    stamp = os.path.getmtime(first / "worksheet50.xsd")
    assert schema_dir() == first
    assert os.path.getmtime(first / "worksheet50.xsd") == stamp
    assert (first / "math50.xsd").exists()


def test_missing_dll_is_reported(tmp_path, monkeypatch):
    monkeypatch.setenv("MCDX_PTC_CORE", str(tmp_path / "nope" / "Ptc.Core.dll"))
    with pytest.raises(SchemaUnavailable, match="Ptc.Core.dll"):
        schema_dir()


def test_non_dotnet_file_is_reported(tmp_path, monkeypatch):
    fake = tmp_path / "Ptc.Core.dll"
    fake.write_bytes(b"MZ not really a PE file" + bytes(200))
    monkeypatch.setenv("MCDX_PTC_CORE", str(fake))
    with pytest.raises(SchemaUnavailable):
        schema_dir()
