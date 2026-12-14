"""Golden notation tests: every math region of the sample worksheet must survive
MathML -> text -> MathML unchanged (identifier labels carried over, as repack does).

KNOWN_GAPS lists regions whose notation does not round-trip yet. Those are
strict xfails: when a fix makes one pass, the test fails until the entry is
removed, so coverage only ratchets upward.
"""

import zipfile

import pytest
from lxml import etree

from conftest import SAMPLE, canonical
from math_notation import mathml_to_string
from mcdx_converter import math_from_string
from mcdx_utils import WS_NS

# Region-id -> reason, for regions that do not round-trip yet.
KNOWN_GAPS = {}


def _math_regions():
    params = []
    with zipfile.ZipFile(SAMPLE) as z:
        root = etree.fromstring(z.read("mathcad/worksheet.xml"))
    for region in root.iter(f"{{{WS_NS}}}region"):
        math = region.find(f"{{{WS_NS}}}math")
        if math is not None and len(math):
            rid = region.get("region-id")
            marks = [pytest.mark.xfail(reason=KNOWN_GAPS[rid], strict=True)] if rid in KNOWN_GAPS else []
            params.append(pytest.param(math[0], id=f"region-{rid}", marks=marks))
    return params


@pytest.mark.parametrize("original", _math_regions())
def test_math_region_roundtrips(original):
    tag = etree.QName(original).localname
    text = mathml_to_string(original)
    rebuilt = math_from_string(text, tag, original)
    assert canonical(rebuilt) == canonical(original), text


# --- notation unit tests: string -> MathML (tags) and back ------------------

from math_notation import string_to_mathml  # noqa: E402


def _tags(s):
    return [etree.QName(e).localname + (f"={e.text}" if e.text else "") for e in string_to_mathml(s).iter()]


def _back(s):
    return mathml_to_string(string_to_mathml(s))


@pytest.mark.parametrize("text,expected", [
    ("x := -1", ["define", "id=x", "real=-1"]),
    ("f(-1)", ["apply", "id=f", "real=-1"]),
    ("2 - 1", ["apply", "minus", "real=2", "real=1"]),
    ("-x", ["apply", "neg", "id=x"]),
    ("-2^2", ["apply", "neg", "apply", "pow", "real=2", "real=2"]),
    ("neg(1)", ["apply", "neg", "real=1"]),
])
def test_negative_literals(text, expected):
    assert _tags(text) == expected
    assert _back(text) == text


@pytest.mark.parametrize("text,expected", [
    ("2π", ["apply", "scale", "real=2", "id=π"]),
    ("2 * π", ["apply", "mult", "real=2", "id=π"]),
    ("3x^2", ["apply", "scale", "real=3", "apply", "pow", "id=x", "real=2"]),
])
def test_implicit_multiplication(text, expected):
    assert _tags(text) == expected
    assert _back(text) == text


@pytest.mark.parametrize("text,expected", [
    ("H := [[1], [2]] =", ["define", "id=H", "eval", "matrix", "real=1", "real=2", "unitOverride", "placeholder"]),
    ("x + 1 =", ["eval", "apply", "plus", "id=x", "real=1", "unitOverride", "placeholder"]),
    ("x = 3", ["apply", "equal", "id=x", "real=3"]),
])
def test_evaluation(text, expected):
    assert _tags(text) == expected
    assert _back(text) == text


@pytest.mark.parametrize("text,expected", [
    ("e^{-x / 2}", ["apply", "pow", "id=e", "apply", "div", "apply", "neg", "id=x", "real=2"]),
    ("e^(-x / 2)", ["apply", "pow", "id=e", "parens", "apply", "div", "apply", "neg", "id=x", "real=2"]),
    ("a / {b * c}", ["apply", "div", "id=a", "apply", "mult", "id=b", "id=c"]),
])
def test_grouping_braces_vs_parens(text, expected):
    assert _tags(text) == expected
    assert _back(text) == text
