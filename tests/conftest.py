"""Shared fixtures: golden worksheets and XML comparison helpers."""

import copy
import os
import zipfile
from types import SimpleNamespace

import pytest
from lxml import etree

from mcdx_converter import cmd_repack, cmd_unpack
from mcdx_utils import WS_NS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "5.57.mcdx")


def canonical(elem: etree._Element) -> bytes:
    """Exclusive C14N of an element, so equal XML compares equal regardless of
    attribute quoting, self-closing tags or inherited namespace declarations."""
    return etree.tostring(copy.deepcopy(elem), method="c14n", exclusive=True)


def read_zip(path: str) -> dict:
    with zipfile.ZipFile(path) as z:
        return {name: z.read(name) for name in z.namelist()}


def regions_by_id(worksheet_xml: bytes) -> dict:
    root = etree.fromstring(worksheet_xml)
    return {r.get("region-id"): r for r in root.iter(f"{{{WS_NS}}}region")}


def unpack(mcdx: str, out_dir: str) -> int:
    return cmd_unpack(SimpleNamespace(input=mcdx, output=out_dir))


def repack(in_dir: str, out_mcdx: str, allow_fallback: bool = False) -> int:
    return cmd_repack(SimpleNamespace(input=in_dir, output=out_mcdx, allow_fallback=allow_fallback))


@pytest.fixture
def unpacked(tmp_path):
    """The sample worksheet unpacked into a temp dir."""
    out = tmp_path / "unpacked"
    assert unpack(SAMPLE, str(out)) == 0
    return out
