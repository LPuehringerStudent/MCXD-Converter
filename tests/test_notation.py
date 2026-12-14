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

PARENS = "grouping Prime implies (exponent, fraction) comes back as explicit ml:parens"
DEFINE_EVAL = "evaluated definition RHS (ml:eval + unitOverride) loses its eval wrapper"
NEG_LITERAL = "negative literal -1 (ml:real) comes back as neg(1)"

KNOWN_GAPS = {
    "1": "implicit multiplication 2π (ml:scale) comes back as mult",
    "2": PARENS,
    "3": PARENS,
    "15": PARENS,
    "16": DEFINE_EVAL,
    "18": NEG_LITERAL,
    "19": DEFINE_EVAL,
    "20": f"{DEFINE_EVAL}; {NEG_LITERAL}",
}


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
