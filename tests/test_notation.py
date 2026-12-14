"""Golden notation tests: every math region of the sample worksheet must survive
MathML -> text -> MathML unchanged (identifier labels carried over, as repack does).

KNOWN_GAPS lists regions whose notation does not round-trip yet. Those are
strict xfails: when a fix makes one pass, the test fails until the entry is
removed, so coverage only ratchets upward.
"""

import copy
import zipfile

import pytest
from lxml import etree

from conftest import SAMPLE, canonical
from math_notation import mathml_to_string
from mcdx_converter import math_from_string
from mcdx_utils import MATH_NS, WS_NS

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


# --- Prime's encodings found in real worksheets (school exercises) ---------

@pytest.mark.parametrize("text,expected", [
    # several arguments: one ml:sequence, as Prime writes every call
    ("clear(f, a, b)", ["apply", "id=clear", "sequence", "id=f", "id=a", "id=b"]),
    ("root(h(t) - 2, t, 12.5, 15)",
     ["apply", "id=root", "sequence", "apply", "minus", "apply", "id=h", "id=t", "real=2", "id=t",
      "real=12.5", "real=15"]),
    ("f(x)", ["apply", "id=f", "id=x"]),
])
def test_calls_with_several_arguments(text, expected):
    assert _tags(text) == expected
    assert _back(text) == text


@pytest.mark.parametrize("text,expected", [
    # a keyword with several arguments nests to the left; a lone keyword has no sequence
    ("x | solve a b c -> 0",
     ["symEval", "id=x", "command", "sequence", "sequence", "sequence", "id=solve", "id=a", "id=b", "id=c",
      "symResult", "real=0"]),
    ("x | float -> 0", ["symEval", "id=x", "command", "id=float", "symResult", "real=0"]),
    ("x | float 3 -> 0", ["symEval", "id=x", "command", "sequence", "id=float", "real=3", "symResult", "real=0"]),
])
def test_keyword_commands(text, expected):
    assert _tags(text) == expected
    assert _back(text) == text


@pytest.mark.parametrize("text,expected", [
    ("d + {c + {b + a}}", ["apply", "plus", "id=d", "apply", "plus", "id=c", "apply", "plus", "id=b", "id=a"]),
    ("d + c + b", ["apply", "plus", "apply", "plus", "id=d", "id=c", "id=b"]),
    ("m * {dv / dt}", ["apply", "mult", "id=m", "apply", "div", "id=dv", "id=dt"]),
    ("3 * {16 / 3}", ["apply", "mult", "real=3", "apply", "div", "real=16", "real=3"]),
    ("F = m * a = m", ["apply", "equal", "apply", "equal", "id=F", "apply", "mult", "id=m", "id=a", "id=m"]),
])
def test_right_nesting_is_grouped(text, expected):
    assert _tags(text) == expected
    assert _back(text) == text


def test_literal_subscript_names():
    el = string_to_mathml("T(t.max) -> 4")
    ident = el[0][1]
    span = ident[0]
    assert etree.QName(span).localname == "Span"
    assert span.text == "t"
    assert etree.QName(span[0]).localname == "Subscript" and span[0].text == "max"
    assert span.nsmap[None] == "http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    assert span[0].nsmap["pw"] == "clr-namespace:Ptc.Wpf;assembly=Ptc.Core"
    assert _back("T(t.max) -> 4") == "T(t.max) -> 4"
    assert _back("t.w := 3") == "t.w := 3"


def test_symbolic_integral_has_no_algorithm():
    symbolic = [t for t in _tags("s(t) := integral(v(t), t, 0, t) -> _") if t.startswith("algorithm")]
    numeric = [t for t in _tags("integral(v(t), t, 0, 1) =") if t.startswith("algorithm")]
    assert symbolic == []
    assert numeric == ["algorithm=autoSelect-adaptive"]


def test_labels_transfer_to_subscripted_names():
    from mcdx_regions import math_from_string
    original = string_to_mathml("t.max := 3")
    original[0].set("labels", "VARIABLE")
    rebuilt = math_from_string("t.max := 4", "define", original)
    assert rebuilt[0].get("labels") == "VARIABLE"


def test_evaluated_symbolic_result():
    """``zero := f(x) = 0 | solve x -> r =``: the "=" evaluates the whole symbolic
    evaluation (Prime: define(eval(symEval))), not its result."""
    text = "zero := f(x) = 0 | solve x -> -0.14 ="
    tags = _tags(text)
    assert tags[:4] == ["define", "id=zero", "eval", "symEval"]
    assert _back(text) == text
    assert _tags("f(x) | solve x -> 1 =")[:2] == ["eval", "symEval"]


@pytest.mark.parametrize("name", ["root", "if", "clear", "maximize", "find", "Find", "odesolve"])
def test_keyword_functions_get_keyword_label(name):
    """Prime only resolves these built-ins with labels="KEYWORD" ("This variable
    requires the 'keyword' label"); ordinary built-ins resolve unlabeled."""
    head = string_to_mathml(f"{name}(a, b) =")[0][0]
    assert head.get("labels") == "KEYWORD"
    assert string_to_mathml("sin(a) =")[0][0].get("labels") is None


def test_arrow_without_result_leaves_it_to_prime():
    assert _tags("s(t) := t^2 ->")[-2:] == ["symResult", "placeholder"]
    assert _back("x + 1 ->") == "x + 1 -> _"
    assert _back("x | solve x ->") == "x | solve x -> _"


def test_integral_algorithm_follows_the_original():
    """Older files (Prime 11) keep an algorithm on some symbolic integrals; an
    edit keeps whatever the original region had."""
    from mcdx_regions import math_from_string
    with_alg = string_to_mathml("integral(a(t), t, 0, 1) =")[0]  # numeric: has an algorithm
    original = string_to_mathml("v(t) := integral(a(t), t, 0, t) -> _")
    original[1][0].append(copy.deepcopy(with_alg.find(f"{{{MATH_NS}}}algorithm")))
    rebuilt = math_from_string("v(t) := integral(a(t), t, 0, t) -> 2", "define", original)
    assert rebuilt.find(f".//{{{MATH_NS}}}algorithm") is not None
    plain = math_from_string("v(t) := integral(a(t), t, 0, t) -> 2", "define",
                             string_to_mathml("v(t) := integral(a(t), t, 0, t) -> _"))
    assert plain.find(f".//{{{MATH_NS}}}algorithm") is None
