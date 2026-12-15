"""MCP server for reading and editing Mathcad Prime .mcdx worksheets.

Run it over stdio with the ``mcdx-mcp`` command (or ``python mcdx_mcp.py``).
Worksheets are held in memory per path. Nothing is written to disk until
``save_worksheet`` is called, and existing files are only replaced with
``overwrite=True``.
"""

import copy
import os
import tempfile
import zipfile
from typing import Any, Dict, List, Optional

from typing_extensions import TypedDict

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from lxml import etree

from mcdx_regions import RepackError
from mcdx_results import results_by_region
from mcdx_schema import SchemaUnavailable, validate_package
from mcdx_script import worksheet_from_script
from mcdx_utils import WS_NS
from mcdx_worksheet import Worksheet
from math_notation import mathml_to_string, string_to_mathml

INSTRUCTIONS = """\
Edit Mathcad Prime worksheets (.mcdx). Workflow: open_worksheet -> list_regions ->
read_region / edit_math / edit_text / add_math / add_text / delete_region -> save_worksheet.
new_worksheet starts an empty worksheet instead (optionally filled from a script of
math and text lines in one call); it exists on disk once save_worksheet writes it.
verify_in_prime calculates the worksheet in Mathcad Prime and returns the values of
"=" evaluations and Prime's error messages.
validate_worksheet checks the current state against Mathcad Prime's own XML schemas
(save_worksheet does too and reports schema_issues).
Math is written in a text notation (call notation_help); check_math validates a
string without changing anything. Edits stay in memory until save_worksheet.
Prime renumbers region ids when it saves a file, so re-list regions after reopening."""

NOTATION_HELP = """\
| Notation | Meaning |
|----------|---------|
| `x := expr` | Definition |
| `f(x, y) := expr` | Function definition |
| `H := [[a, b], [c, d]]` | Matrix (rows of columns) |
| `W[i] := expr` | Indexed variable definition |
| `expr = ` / `x = 3` | Evaluation / equality |
| `y := expr =` | Definition that also shows its value |
| `expr -> result` | Symbolic evaluation; `expr ->` lets Prime fill in the result |
| `expr \\| solve x -> result` | Symbolic evaluation with keyword |
| `eqs \\| solve a b, float 3 ->` | Several keywords; a keyword with several variables |
| `g(a, b)`, `root(f(x), x, 0, 3)` | Call with several arguments |
| `t.max` | Name with a literal subscript (t with subscript max) |
| `{a + b} / 2`, `a + {b + c}` | Grouping Prime implies (not shown); `(a + b)` shows parentheses |
| `derivative(f(x), x)`, `derivative(f(x), x, 2)` | Derivatives |
| `integral(f(x), x, a, b)` | Definite integral |
| `limit(f(x), x, ∞)` | Limit |
| `sqrt(x)`, `nthroot(n, x)` | Roots |
| `+ - * / ^` | Operators |
| `<  >  ≤  ≥  ≠`, `∧  ∨  ¬` | Comparisons, and/or/not (`¬(a ≠ b)` needs the parentheses) |
| `π`, `e`, `∞` | Constants |
| `x ≡ expr` | Global definition |
| `s := 5km`, `T := 20°C` | Units: number followed by unit name (`m * g =` gives newtons) |
| `s / t = _ km / hr` | Evaluation shown in these units |
| `i := 0..10`, `x := 0, 0.5..2` | Range (second value sets the step) |
| `"text"` | String, e.g. `error("negative")` |
| `f(x) := {t ← x; t + 1}` | Program block, statements separated by `;` |
| `{if c {a} elseif d {b} else {e}}` | Conditional statement |
| `{for i ∈ 1..n {s ← s + i}; s}` | For loop |
| `{while k < n {k ← k + 1}; k}` | While loop |
| `return x`, `break`, `continue` | In programs |
| `{try {1 / x} catch {0}}` | On error |
| `{5;}` | One-expression program (`{5}` is grouping) |

Plots, solve blocks and components are not editable: regions using them are
kept verbatim unless you replace them."""

server = MCPServer("mcdx", instructions=INSTRUCTIONS)

SESSIONS: Dict[str, Worksheet] = {}

class RegionSummary(TypedDict):
    id: str
    type: str
    parent_id: Optional[str]
    content: str


class Region(TypedDict, total=False):
    region_id: str
    type: str
    parent_region_id: str
    math_string: str
    math_tag: str
    text: str
    description: str
    result_ref: Optional[str]
    item_idref: Optional[str]
    is_text_block: Optional[str]
    attributes: Dict[str, str]


class Opened(TypedDict):
    path: str
    regions: int
    dirty: bool


class RegionList(TypedDict):
    regions: List[RegionSummary]


class Edited(TypedDict):
    region: RegionSummary
    dirty: bool


class Added(TypedDict):
    region_id: str
    region: RegionSummary
    dirty: bool


class Deleted(TypedDict):
    deleted: str
    dirty: bool


class MathCheck(TypedDict):
    ok: bool
    error: Optional[str]
    normalized: Optional[str]


class Saved(TypedDict):
    saved_to: str
    schema_issues: Optional[List[str]]  # None: Prime's schemas not available, not checked


class SchemaProblem(TypedDict):
    part: str
    line: int
    message: str


class Validation(TypedDict):
    valid: bool
    issues: List[SchemaProblem]


class Closed(TypedDict):
    closed: str


class PrimeChange(TypedDict):
    region_id: str
    kind: str  # "math": Prime reads it differently; "attributes": same math, different labels etc.;
    # "text": a text region's text differs or is missing
    ours: str
    prime: str


class CalcResult(TypedDict):
    region_id: str
    math: str
    value: Optional[str]     # what Prime shows after "=", in the text notation
    symbolic: Optional[str]  # what Prime shows after "->"
    error: Optional[str]     # Prime's error message for this region


class PrimeVerification(TypedDict):
    loaded: bool
    error: Optional[str]
    seconds: float
    math_regions_checked: int
    changed_by_prime: List[PrimeChange]
    results: List[CalcResult]
    pending: int  # results Prime had not finished calculating (0 normally)


READ_ONLY = ToolAnnotations(readOnlyHint=True)
EDIT = ToolAnnotations(readOnlyHint=False, destructiveHint=False)


def _key(path: str) -> str:
    return os.path.abspath(os.path.expanduser(path))


def _sheet(path: str) -> Worksheet:
    """The open worksheet for ``path``; opens it on first use."""
    key = _key(path)
    if key not in SESSIONS:
        try:
            SESSIONS[key] = Worksheet.open(key)
        except FileNotFoundError:
            raise ToolError(f"file not found: {key}") from None
        except (OSError, ValueError) as e:
            raise ToolError(str(e)) from None
    return SESSIONS[key]


def _content(region: Dict[str, Any]) -> str:
    if region["type"] == "math":
        return region.get("math_string", "")
    if region["type"] == "text":
        return region.get("text", "")
    if region["type"] == "plot":
        return (region.get("description") or "").splitlines()[0] if region.get("description") else ""
    return ""


def _summary(region: Dict[str, Any]) -> RegionSummary:
    return {"id": region["region_id"], "type": region["type"],
            "parent_id": region.get("parent_region_id"), "content": _content(region)}


def _run(fn, *args, **kwargs):
    """Call a Worksheet method, turning its errors into tool errors."""
    try:
        return fn(*args, **kwargs)
    except KeyError as e:
        raise ToolError(e.args[0] if e.args else str(e)) from None
    except (RepackError, ValueError, FileExistsError, OSError) as e:
        raise ToolError(str(e)) from None


@server.tool(annotations=READ_ONLY)
def open_worksheet(path: str) -> Opened:
    """Open a .mcdx worksheet (absolute path) and return how many regions it has."""
    ws = _sheet(path)
    return {"path": _key(path), "regions": len(ws.regions()), "dirty": ws.dirty}


@server.tool(annotations=EDIT)
def new_worksheet(path: str, script: Optional[str] = None, overwrite: bool = False) -> Opened:
    """Start a new, empty worksheet (Prime's default settings) that will be saved
    to ``path`` (absolute, .mcdx). ``script`` fills it in one go, one region per
    line from top to bottom: math in the text notation, or text when the line
    starts with " (consecutive " lines are one text region, a blank line ends it;
    lines starting with # are ignored). Example: '" Free fall\ng := 9.81\ng * 2 ='.
    Nothing is written until save_worksheet; afterwards edit it like any open
    worksheet. If ``path`` already exists this refuses unless overwrite=true (and
    save_worksheet then needs overwrite=true too)."""
    key = _key(path)
    if key in SESSIONS:
        raise ToolError(f"{key} is already open; close_worksheet it first")
    if os.path.exists(key) and not overwrite:
        raise ToolError(f"{key} already exists; open_worksheet it, choose another path or pass overwrite=true")
    ws = _run(worksheet_from_script, script, key) if script else Worksheet.new(key)
    SESSIONS[key] = ws
    return {"path": key, "regions": len(ws.regions()), "dirty": ws.dirty}


@server.tool(annotations=READ_ONLY)
def list_regions(path: str) -> RegionList:
    """List all regions in document order: id, type (math/text/plot/unknown),
    parent_id (set for inline math inside a text region) and content (math in
    text notation, or plain text)."""
    ws = _sheet(path)
    return {"regions": [_summary(r) for r in ws.regions()]}


@server.tool(annotations=READ_ONLY)
def read_region(path: str, region_id: str) -> Region:
    """All fields of one region, including layout attributes."""
    return _run(_sheet(path).region, region_id)


@server.tool(annotations=EDIT)
def edit_math(path: str, region_id: str, math: str) -> Edited:
    """Replace a math region's expression (text notation, see notation_help).
    Fails without changing anything if the expression doesn't parse."""
    ws = _sheet(path)
    _run(ws.set_math, region_id, math)
    return {"region": _summary(ws.region(region_id)), "dirty": ws.dirty}


@server.tool(annotations=EDIT)
def edit_text(path: str, region_id: str, text: str) -> Edited:
    """Replace a text region's text, one paragraph per line. The region's font,
    size and colours are kept, and so is the formatting (bold, italic, ...) of
    every line and word you leave unchanged; new words take the formatting next
    to them. Inline math inside the region is kept."""
    ws = _sheet(path)
    _run(ws.set_text, region_id, text)
    return {"region": _summary(ws.region(region_id)), "dirty": ws.dirty}


@server.tool(annotations=EDIT)
def add_math(path: str, math: str, after: Optional[str] = None) -> Added:
    """Add a math region below region ``after`` (default: at the end). Returns its id."""
    ws = _sheet(path)
    rid = _run(ws.add_math, math, after)
    return {"region_id": rid, "region": _summary(ws.region(rid)), "dirty": ws.dirty}


@server.tool(annotations=EDIT)
def add_text(path: str, text: str, after: Optional[str] = None, like: Optional[str] = None) -> Added:
    """Add a text region below region ``after`` (default: at the end); one paragraph
    per line. ``like``: id of a text region whose formatting and left edge to copy
    (e.g. an existing section heading); otherwise Prime's default text style.
    Returns its id."""
    ws = _sheet(path)
    rid = _run(ws.add_text, text, after, like)
    return {"region_id": rid, "region": _summary(ws.region(rid)), "dirty": ws.dirty}


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True))
def delete_region(path: str, region_id: str) -> Deleted:
    """Delete a region (a text region's inline math goes with it). Inline math
    can't be deleted on its own."""
    ws = _sheet(path)
    _run(ws.delete, region_id)
    return {"deleted": region_id, "dirty": ws.dirty}


@server.tool(annotations=READ_ONLY)
def check_math(math: str) -> MathCheck:
    """Check that an expression parses, without touching any worksheet.
    ``normalized`` is how it will read back after saving."""
    try:
        normalized = mathml_to_string(string_to_mathml(math))
    except Exception as e:  # noqa: BLE001 - report any parse failure
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "normalized": None}
    return {"ok": True, "error": None, "normalized": normalized}


@server.tool(annotations=READ_ONLY)
def notation_help() -> str:
    """The text notation used for math in this server."""
    return NOTATION_HELP


@server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True))
def save_worksheet(path: str, out_path: Optional[str] = None, overwrite: bool = False) -> Saved:
    """Write the worksheet to ``out_path`` (default: back to ``path``).
    Replacing an existing file, including the original, needs overwrite=true.
    Like "Save As": after saving to ``out_path`` the worksheet is open under
    ``out_path``, and ``path`` refers to the file on disk again (unchanged)."""
    ws = _sheet(path)
    target = _key(out_path) if out_path else None
    if target is not None and target != _key(path) and target in SESSIONS and SESSIONS[target].dirty:
        raise ToolError(f"{target} is open with unsaved changes; save or close it first")
    saved = _run(ws.save, target, overwrite)
    if saved != _key(path):
        SESSIONS.pop(_key(path), None)
        SESSIONS[saved] = ws
    try:
        issues: Optional[List[str]] = [str(i) for i in validate_package(saved)]
    except SchemaUnavailable:
        issues = None
    return {"saved_to": saved, "schema_issues": issues}


@server.tool(annotations=READ_ONLY)
def validate_worksheet(path: str) -> Validation:
    """Check the worksheet as it is now (unsaved edits included) against the XML
    schemas of the installed Mathcad Prime. Fast; Prime itself need not be running.
    A valid file can still be refused by Prime (verify_in_prime checks that)."""
    ws = _sheet(path)
    try:
        issues = validate_package(ws.to_bytes())
    except SchemaUnavailable as e:
        raise ToolError(f"Prime's schemas are not available: {e}") from None
    return {"valid": not issues,
            "issues": [{"part": i.part, "line": i.line, "message": i.message} for i in issues]}


@server.tool(annotations=READ_ONLY)
def close_worksheet(path: str, discard: bool = False) -> Closed:
    """Forget an open worksheet. Refuses if it has unsaved edits, unless discard=true."""
    key = _key(path)
    ws = SESSIONS.get(key)
    if ws is not None and ws.dirty and not discard:
        raise ToolError(f"{key} has unsaved changes; save_worksheet first or pass discard=true")
    SESSIONS.pop(key, None)
    return {"closed": key}


try:  # optional: only with the Prime harness (prime_check.py) installed
    import prime_check
except ImportError:  # pragma: no cover
    prime_check = None


def _math_in_order(data: bytes) -> List[tuple]:
    """(region-id, canonical math XML) for each math region, in document order.

    Prime renumbers region ids when it saves, so files are compared by position.
    """
    with zipfile.ZipFile(_bytes_io(data)) as z:
        root = etree.fromstring(z.read("mathcad/worksheet.xml"))
    result = []
    for region in root.iter(f"{{{WS_NS}}}region"):
        math = region.find(f"{{{WS_NS}}}math")
        if math is not None and len(math):
            result.append((region.get("region-id"), math[0]))
    return result


def _texts_in_order(data: bytes) -> List[tuple]:
    """(region-id, text) for each text region, in document order."""
    ws = Worksheet.from_bytes(data, "verify.mcdx")
    return [(r["region_id"], r.get("text", "")) for r in ws.regions() if r["type"] == "text"]


def _bytes_io(data: bytes):
    import io
    return io.BytesIO(data)


ML = "{http://schemas.mathsoft.com/math50}"


def _symbolic_result(elem) -> Optional[str]:
    """Prime's symbolic result ("-> r") of a math region, if it has one."""
    for sym in elem.iter(f"{ML}symResult"):
        if len(sym) and etree.QName(sym[0]).localname != "placeholder":
            return mathml_to_string(sym[0])
    return None


def _without_symbolic_results(elem):
    """Copy without symResult contents: Prime computes those, they are results."""
    elem = copy.deepcopy(elem)
    for sym in elem.iter(f"{ML}symResult"):
        for child in list(sym):
            sym.remove(child)
    return elem


def _c14n(elem) -> bytes:
    """Canonical XML for comparing our math with Prime's. Labels Prime marks as
    contextual (references to defined names, built-in constants) are dropped:
    Prime recomputes them on every calculation."""
    elem = copy.deepcopy(elem)
    for ident in elem.iter("{http://schemas.mathsoft.com/math50}id"):
        if ident.get("label-is-contextual") == "true":
            ident.attrib.pop("label-is-contextual")
            ident.attrib.pop("labels", None)
    return etree.tostring(elem, method="c14n", exclusive=True)


if prime_check is not None:
    @server.tool(annotations=READ_ONLY)
    def verify_in_prime(path: str) -> PrimeVerification:
        """Calculate the worksheet as it is now (unsaved edits included) in Mathcad
        Prime and return what Prime computed: ``results`` has the value of every
        ``x =`` (``value``), the result of every ``expr ->`` (``symbolic``; write
        ``expr ->`` to let Prime fill it in) and Prime's error messages.
        Also reports whether Prime accepted the file and ``changed_by_prime``:
        math regions Prime re-encoded differently from what we wrote ("math": reads
        differently, "attributes": same math) and text regions whose text Prime
        changed or dropped ("text"). Plot regions are not compared.
        Needs Mathcad Prime (under Wine) running; takes a few seconds. Nothing is
        written to ``path``."""
        if not prime_check.prime_available():
            raise ToolError("Mathcad Prime is not available (see prime_check.py for configuration)")
        ws = _sheet(path)
        data = ws.to_bytes()
        changes: List[PrimeChange] = []
        results: List[CalcResult] = []
        checked = 0
        with tempfile.TemporaryDirectory(prefix="mcdx-verify-") as tmp:
            ours = os.path.join(tmp, "worksheet.mcdx")
            with open(ours, "wb") as f:
                f.write(data)
            result = prime_check.check_in_prime(ours, keep_dir=os.path.join(tmp, "prime"))
            if result.loaded and result.resaved_path:
                with open(result.resaved_path, "rb") as f:
                    prime_data = f.read()
                theirs = _math_in_order(prime_data)
                mine = _math_in_order(data)
                checked = len(mine)
                if len(theirs) != len(mine):
                    changes.append({"region_id": "*", "kind": "math", "ours": f"{len(mine)} math regions",
                                    "prime": f"{len(theirs)} math regions"})
                our_texts, prime_texts = _texts_in_order(data), _texts_in_order(prime_data)
                if len(our_texts) != len(prime_texts):
                    changes.append({"region_id": "*", "kind": "text", "ours": f"{len(our_texts)} text regions",
                                    "prime": f"{len(prime_texts)} text regions"})
                for (rid, a), (_prime_rid, b) in zip(our_texts, prime_texts):
                    if a != b:
                        changes.append({"region_id": rid, "kind": "text", "ours": a, "prime": b})
                calculated = results_by_region(prime_data)
                # Prime renumbers regions on save: map its ids back to ours by position.
                for (rid, a), (prime_rid, b) in zip(mine, theirs):
                    ours_text = mathml_to_string(a)
                    if _c14n(_without_symbolic_results(a)) != _c14n(_without_symbolic_results(b)):
                        prime_text = mathml_to_string(b)
                        kind = "attributes" if ours_text == prime_text else "math"
                        changes.append({"region_id": rid, "kind": kind, "ours": ours_text, "prime": prime_text})
                    calc = calculated.get(prime_rid)
                    value = calc.value if calc else None
                    error = calc.error if calc else None
                    symbolic = _symbolic_result(b)
                    if value is not None or error is not None or symbolic is not None:
                        results.append({"region_id": rid, "math": ours_text, "value": value,
                                        "symbolic": symbolic, "error": error})
        return {"loaded": result.loaded, "error": result.error, "seconds": round(result.seconds, 1),
                "math_regions_checked": checked, "changed_by_prime": changes, "results": results,
                "pending": result.pending}


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
