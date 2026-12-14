"""MCP server for reading and editing Mathcad Prime .mcdx worksheets.

Run it over stdio with the ``mcdx-mcp`` command (or ``python mcdx_mcp.py``).
Worksheets are held in memory per path. Nothing is written to disk until
``save_worksheet`` is called, and existing files are only replaced with
``overwrite=True``.
"""

import os
from typing import Any, Dict, List, Optional

from typing_extensions import TypedDict

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from mcdx_regions import RepackError
from mcdx_worksheet import Worksheet
from math_notation import mathml_to_string, string_to_mathml

INSTRUCTIONS = """\
Edit Mathcad Prime worksheets (.mcdx). Workflow: open_worksheet -> list_regions ->
read_region / edit_math / edit_text / add_math / delete_region -> save_worksheet.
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
| `expr -> result` | Symbolic evaluation |
| `expr \\| solve x -> result` | Symbolic evaluation with keyword |
| `derivative(f(x), x)`, `derivative(f(x), x, 2)` | Derivatives |
| `integral(f(x), x, a, b)` | Definite integral |
| `limit(f(x), x, ∞)` | Limit |
| `sqrt(x)`, `nthroot(n, x)` | Roots |
| `+ - * / ^`, `>` | Operators |
| `π`, `e`, `∞` | Constants |

Units, programming blocks and plots are not editable: regions using them are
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


class Closed(TypedDict):
    closed: str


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
    """Replace a text region's text (becomes plain text in the region's font).
    Inline math inside the region is kept."""
    ws = _sheet(path)
    _run(ws.set_text, region_id, text)
    return {"region": _summary(ws.region(region_id)), "dirty": ws.dirty}


@server.tool(annotations=EDIT)
def add_math(path: str, math: str, after: Optional[str] = None) -> Added:
    """Add a math region below region ``after`` (default: at the end). Returns its id."""
    ws = _sheet(path)
    rid = _run(ws.add_math, math, after)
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
    Replacing an existing file, including the original, needs overwrite=true."""
    ws = _sheet(path)
    target = _key(out_path) if out_path else None
    saved = _run(ws.save, target, overwrite)
    return {"saved_to": saved}


@server.tool(annotations=READ_ONLY)
def close_worksheet(path: str, discard: bool = False) -> Closed:
    """Forget an open worksheet. Refuses if it has unsaved edits, unless discard=true."""
    key = _key(path)
    ws = SESSIONS.get(key)
    if ws is not None and ws.dirty and not discard:
        raise ToolError(f"{key} has unsaved changes; save_worksheet first or pass discard=true")
    SESSIONS.pop(key, None)
    return {"closed": key}


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
