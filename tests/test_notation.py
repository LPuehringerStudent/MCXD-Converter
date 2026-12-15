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


# --- units, ranges, programs -------------------------------------------------

# As Prime 12 saved them after calculating (from Prime's own re-saves and its
# templates). Each must survive MathML -> text -> MathML, labels included.
_ML = 'xmlns:ml="http://schemas.mathsoft.com/math50"'
_SPAN = ('xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" '
         'xmlns:pw="clr-namespace:Ptc.Wpf;assembly=Ptc.Core"')
PRIME_FORMS = {
    "s := 5km": '<ml:define><ml:id labels="*" xml:space="preserve">s</ml:id><ml:apply><ml:scale/><ml:real>5</ml:real>'
                '<ml:id labels="UNIT" label-is-contextual="true" xml:space="preserve">km</ml:id></ml:apply></ml:define>',
    "s / t = _ km / hr": '<ml:eval><ml:apply><ml:div/><ml:id labels="VARIABLE" label-is-contextual="true" xml:space="preserve">s</ml:id>'
                         '<ml:id labels="VARIABLE" label-is-contextual="true" xml:space="preserve">t</ml:id></ml:apply>'
                         '<ml:unitOverride><ml:apply><ml:div/><ml:id labels="*" xml:space="preserve">km</ml:id>'
                         '<ml:id labels="*" xml:space="preserve">hr</ml:id></ml:apply></ml:unitOverride></ml:eval>',
    "p.std = _ mm.Hg": '<ml:eval><ml:id labels="CONSTANT" label-is-contextual="true" xml:space="preserve">'
                       f'<Span {_SPAN}>p<pw:Subscript>std</pw:Subscript></Span></ml:id><ml:unitOverride>'
                       f'<ml:id labels="UNIT" xml:space="preserve"><Span {_SPAN}>mm<pw:Subscript>Hg</pw:Subscript></Span>'
                       '</ml:id></ml:unitOverride></ml:eval>',
    "T := 20°C": '<ml:define><ml:id labels="*" xml:space="preserve">T</ml:id><ml:apply><ml:scale/><ml:real>20</ml:real>'
                 '<ml:id labels="UNIT" label-is-contextual="true" xml:space="preserve">°C</ml:id></ml:apply></ml:define>',
    "j := 0, 0.5..2": '<ml:define><ml:id labels="*" xml:space="preserve">j</ml:id><ml:range><ml:sequence><ml:real>0</ml:real>'
                      '<ml:real>0.5</ml:real></ml:sequence><ml:real>2</ml:real></ml:range></ml:define>',
    "s(n) := {t ← 0; for i ∈ 1..n {t ← t + i}; t}":
        '<ml:define><ml:function><ml:id labels="*" xml:space="preserve">s</ml:id><ml:boundVars><ml:id labels="*" xml:space="preserve">n</ml:id>'
        '</ml:boundVars></ml:function><ml:program><ml:localDefine><ml:id labels="*" xml:space="preserve">t</ml:id><ml:real>0</ml:real>'
        '</ml:localDefine><ml:for><ml:id labels="*" xml:space="preserve">i</ml:id><ml:range><ml:real>1</ml:real>'
        '<ml:id labels="VARIABLE" label-is-contextual="true" xml:space="preserve">n</ml:id></ml:range><ml:program><ml:localDefine>'
        '<ml:id labels="*" xml:space="preserve">t</ml:id><ml:apply><ml:plus/><ml:id labels="VARIABLE" label-is-contextual="true" '
        'xml:space="preserve">t</ml:id><ml:id labels="VARIABLE" label-is-contextual="true" xml:space="preserve">i</ml:id></ml:apply>'
        '</ml:localDefine></ml:program></ml:for><ml:id labels="VARIABLE" label-is-contextual="true" xml:space="preserve">t</ml:id>'
        '</ml:program></ml:define>',
    "g(x) := {if x < 0 {-1} elseif x = 0 {0} else {1}}":
        '<ml:define><ml:function><ml:id labels="*" xml:space="preserve">g</ml:id><ml:boundVars><ml:id labels="*" xml:space="preserve">x</ml:id>'
        '</ml:boundVars></ml:function><ml:program><ml:if><ml:test><ml:apply><ml:lessThan/><ml:id xml:space="preserve">x</ml:id>'
        '<ml:real>0</ml:real></ml:apply></ml:test><ml:then><ml:program><ml:real>-1</ml:real></ml:program></ml:then><ml:elseif>'
        '<ml:test><ml:apply><ml:equal/><ml:id xml:space="preserve">x</ml:id><ml:real>0</ml:real></ml:apply></ml:test><ml:then>'
        '<ml:program><ml:real>0</ml:real></ml:program></ml:then></ml:elseif><ml:else><ml:program><ml:real>1</ml:real></ml:program>'
        '</ml:else></ml:if></ml:program></ml:define>',
    'h(x) := {if x < 0 {error("negative")}; sqrt(x)}':
        '<ml:define><ml:function><ml:id labels="*" xml:space="preserve">h</ml:id><ml:boundVars><ml:id labels="*" xml:space="preserve">x</ml:id>'
        '</ml:boundVars></ml:function><ml:program><ml:if><ml:test><ml:apply><ml:lessThan/><ml:id xml:space="preserve">x</ml:id>'
        '<ml:real>0</ml:real></ml:apply></ml:test><ml:then><ml:program><ml:apply><ml:id labels="FUNCTION" label-is-contextual="true" '
        'xml:space="preserve">error</ml:id><ml:str xml:space="preserve">negative</ml:str></ml:apply></ml:program></ml:then></ml:if>'
        '<ml:apply><ml:nthRoot/><ml:placeholder/><ml:id xml:space="preserve">x</ml:id></ml:apply></ml:program></ml:define>',
    "e(x) := {try {1 / x} catch {5}}":
        '<ml:define><ml:function><ml:id labels="*" xml:space="preserve">e</ml:id><ml:boundVars><ml:id labels="*" xml:space="preserve">x</ml:id>'
        '</ml:boundVars></ml:function><ml:program><ml:tryCatch><ml:program><ml:apply><ml:div/><ml:real>1</ml:real>'
        '<ml:id xml:space="preserve">x</ml:id></ml:apply></ml:program><ml:program><ml:real>5</ml:real></ml:program></ml:tryCatch>'
        '</ml:program></ml:define>',
}


@pytest.mark.parametrize("text", list(PRIME_FORMS))
def test_prime_forms_roundtrip(text):
    original = etree.fromstring(f"<root {_ML}>{PRIME_FORMS[text]}</root>")[0]
    assert mathml_to_string(original) == text
    rebuilt = math_from_string(text, etree.QName(original).localname, original)
    assert canonical(rebuilt) == canonical(original)


@pytest.mark.parametrize("text", [
    "w(n) := {k ← 0; while k * k < n {k ← k + 1}; k}",
    "r(x) := {if x < 0 {return 0}; x}",
    "b(n) := {t ← 0; for i ∈ 1..10 {if i > n {break}; t ← t + i}; t}",
    "c(n) := {t ← 0; for i ∈ 1..n {if i = 2 {continue}; t ← t + i}; t}",
    "inside(x) := {if x ≥ 0 ∧ x ≤ 1 ∨ ¬(x ≠ 5) {1} else {0}}",
    "one := {5;}",
    "i := 0..n + 1",
    "y := 3m / s^2 = _ km / hr^2",
])
def test_programs_and_ranges_read_back(text):
    assert _back(text) == text


def test_program_spellings():
    assert _back("f(x) := {a := x; for i in 1..3 {a := a + i}; a}") == "f(x) := {a ← x; for i ∈ 1..3 {a ← a + i}; a}"
    assert _back("t := x >= 0 ∧ x != 1 ∧ x <= 2") == "t := x ≥ 0 ∧ x ≠ 1 ∧ x ≤ 2"


def test_braces_group_unless_a_block():
    assert _tags("z := {a + b} / 2")[:4] == ["define", "id=z", "apply", "div"]
    assert _tags("one := {5;}") == ["define", "id=one", "program", "real=5"]
    assert _tags("p := if(x > 0, 1, 2)")[3] == "id=if"  # the if function, not a statement


def test_placeholder_is_not_a_name():
    assert _tags("f(x) -> _")[-2:] == ["symResult", "placeholder"]
    assert _tags("p := in_Hg") == ["define", "id=p", "id=in_Hg"]


def test_local_definitions_get_default_labels():
    from mcdx_regions import math_from_string as build
    math = build("f(x) := {t ← x; for i ∈ 1..3 {t ← t + i}; t}")
    defined = [e for e in math.iter(f"{{{MATH_NS}}}id") if e.get("labels") == "*"]
    assert [e.text for e in defined] == ["f", "x", "t", "i", "t"]
