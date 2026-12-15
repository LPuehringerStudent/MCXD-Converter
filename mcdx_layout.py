"""Estimated sizes of new regions, so regions added below each other don't overlap.

Prime stores every region's rendered size (``actualWidth``/``actualHeight``,
in 1/96 inch) and lays regions out by their ``top``/``left``. A region we
create has never been rendered, so its size is estimated from the structure of
its math: stacked constructs (fractions, matrices, derivatives, integrals,
keyword lists) are taller than a line. Prime replaces the estimate with the
real size when it saves the worksheet; only the placement of the regions
below depends on it. An ``=`` evaluation shows its value, which can be a
matrix: it is taken to be as tall as the tallest value it refers to (``M * 2 =``
is as tall as ``M``); a ``solve`` whose result Prime fills in (``... | solve x ->``)
gets room for three solutions. Text wraps at the region's width (Prime uses
200 when there is none). The constants were fitted to the sizes Prime 11/12 wrote
for real worksheets (default 11 pt math).
"""

import math
from typing import Dict, Iterable, Optional, Tuple

from lxml import etree

from mcdx_utils import MATH_NS
from mcdx_xaml import flowdocument_text
from math_notation import mathml_to_string

LINE = 17.6          # one line of math
TEXT_LINE = 13.9     # each line of 11 pt Tahoma text ...
TEXT_PAD = 3.8       # ... plus the text region's border
TEXT_CHAR = 6.5      # average width of a character of text
TEXT_MIN_WIDTH = 200.0          # Prime's width for a text region without one
TEXT_MAX_WIDTH = 604.72440944881885  # the page between the margins (A4)
SOLUTIONS = 3        # rows reserved for a solve result Prime fills in
REGION_PAD = 8.0     # a math region's border around its content
CHAR_WIDTH = 6.5     # average width of a character of the text form (spaces dropped)
WIDTH_BASE = 30.0    # border and operator spacing
MIN_WIDTH = 20.0


def _name(e: etree._Element) -> str:
    return etree.QName(e).localname if isinstance(e.tag, str) else ""


def _height(e: etree._Element, values: Dict[str, float]) -> float:
    def h(k: etree._Element) -> float:
        return _height(k, values)

    tag = _name(e)
    kids = [k for k in e if isinstance(k.tag, str)]
    if tag in ("id", "real", "placeholder", "str", "complex"):
        return LINE + (4.0 if len(e) else 0.0)  # literal subscript (XAML Span)
    if tag == "unitOverride":
        return 0.0
    if tag == "eval" and kids:
        referenced = [values.get(i.text or "", 0.0) for i in kids[0].iter(f"{{{MATH_NS}}}id")]
        return max([h(k) for k in kids] + referenced)
    if tag == "program":  # statements stacked, one per line
        return sum(h(k) for k in kids) + 2.0 * max(0, len(kids) - 1) + 4.0
    if tag in ("then", "else", "test", "lowerBound", "upperBound"):
        return max((h(k) for k in kids), default=LINE)
    if tag == "if":  # "if test" and its block, then each elseif/else
        return sum(h(k) for k in kids if _name(k) in ("then", "elseif", "else")) + 2.0 * len(kids)
    if tag == "elseif":
        return sum(h(k) for k in kids)
    if tag in ("for", "while"):  # header line, then the block
        return LINE + h(kids[-1]) if kids else LINE
    if tag == "tryCatch":
        return sum(h(k) for k in kids)
    if tag == "matrix":
        rows = int(e.get("rows", "1") or 1)
        tallest = max((h(k) for k in kids), default=LINE)
        return rows * tallest + 2.0
    if tag == "parens":
        return h(kids[0]) + 2.0 if kids else LINE
    if tag == "symEval":
        commands = sum(1 for k in kids if _name(k) == "command")
        others = max((h(k) for k in kids if _name(k) != "command"), default=LINE)
        result = next((k for k in kids if _name(k) == "symResult"), None)
        open_result = result is not None and len(result) and _name(result[0]) == "placeholder"
        solving = any(i.text == "solve" for k in kids if _name(k) == "command" for i in k.iter(f"{{{MATH_NS}}}id"))
        if open_result and solving:
            others = max(others, SOLUTIONS * LINE + 2.0)
        return max(others, (commands + 1) * LINE + 4.0 if commands else LINE)
    if tag == "apply" and kids:
        op, args = _name(kids[0]), kids[1:]
        heights = [h(a) for a in args] or [LINE]
        if op == "div" and len(args) == 2:
            return heights[0] + heights[1] + 4.0
        if op == "pow" and len(args) == 2:
            return heights[0] + 0.6 * heights[1]
        if op in ("nthRoot", "sqrt"):
            return heights[-1] + 4.0
        if op == "indexer":
            return heights[0] + 4.0
        if op == "derivative":
            return max(max(heights), 2 * LINE + 10.0)
        if op == "integral":
            bounded = any(_name(a) in ("lowerBound", "upperBound") for a in args)
            return max(max(heights), 2 * LINE + 14.0 if bounded else LINE + 14.0)
        if op == "limit":
            return max(heights) + 24.0
        return max(heights)
    return max((h(k) for k in kids), default=LINE)


def defined_value(math_inner: etree._Element, values: Optional[Dict[str, float]] = None) -> Optional[Tuple[str, float]]:
    """(name, height of its value) if ``math_inner`` defines a variable."""
    if _name(math_inner) != "define" or len(math_inner) < 2 or _name(math_inner[0]) != "id":
        return None
    return math_inner[0].text or "", _height(math_inner[1], values or {})


def value_heights(maths: Iterable[etree._Element]) -> Dict[str, float]:
    """name -> height of its value, for the variables these math elements
    define (in order, so later definitions win)."""
    values: Dict[str, float] = {}
    for m in maths:
        found = defined_value(m, values)
        if found:
            values[found[0]] = found[1]
    return values


def math_size(math_inner: etree._Element, values: Optional[Dict[str, float]] = None) -> Tuple[float, float]:
    """(actualWidth, actualHeight) estimate for a math region holding
    ``math_inner``; ``values`` (from :func:`value_heights`) sizes ``=`` results."""
    try:
        text = mathml_to_string(math_inner)
    except Exception:  # noqa: BLE001 - size is only an estimate
        text = " ".join(t.strip() for t in math_inner.itertext() if t.strip())
    width = max(MIN_WIDTH, CHAR_WIDTH * len(text.replace(" ", "")) + WIDTH_BASE)
    return round(width, 2), round(_height(math_inner, values or {}) + REGION_PAD, 2)


def text_width(flowdoc: etree._Element) -> float:
    """A width for a new text region: its longest paragraph on one line, at
    least Prime's default and at most the page."""
    longest = max(len(p) for p in flowdocument_text(flowdoc).split("\n"))
    return round(min(TEXT_MAX_WIDTH, max(TEXT_MIN_WIDTH, TEXT_CHAR * longest + REGION_PAD)), 2)


def text_size(flowdoc: etree._Element, width: float) -> Tuple[float, float]:
    """(actualWidth, actualHeight) estimate for a text region of ``width``
    with this FlowDocument; paragraphs wider than that wrap."""
    usable = max(TEXT_CHAR, width - REGION_PAD)
    lines = sum(max(1, math.ceil(TEXT_CHAR * len(p) / usable)) for p in flowdocument_text(flowdoc).split("\n"))
    return round(width, 2), round(TEXT_PAD + TEXT_LINE * lines, 2)
