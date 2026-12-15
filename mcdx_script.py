"""Worksheets as a plain script: one region per line, top to bottom.

    " Free fall                   text (a line starting with ", as in Prime)
    " without air resistance      consecutive text lines: one region, one paragraph each
    g := 9.81                     everything else: one math region (text notation)
    h(t) := g * t^2 / 2
    h(3) =
    # a comment                   ignored, like blank lines (a blank line also ends
                                  a text region)

``mcdx new sheet.mcdx --from sheet.txt`` builds a worksheet from it and
``mcdx show --script`` prints one. A script holds only math and text; plots,
layout and formatting are not part of it.
"""

from typing import List, NamedTuple

from mcdx_regions import RepackError
from mcdx_worksheet import Worksheet


class ScriptItem(NamedTuple):
    kind: str     # "math" or "text"
    content: str  # math in text notation, or text with one paragraph per line
    line: int     # 1-based line where it starts


def parse_script(script: str) -> List[ScriptItem]:
    items: List[ScriptItem] = []
    text: List[str] = []
    text_line = 0

    def end_text() -> None:
        nonlocal text
        if text:
            items.append(ScriptItem("text", "\n".join(text), text_line))
            text = []

    for number, raw in enumerate(script.splitlines(), 1):
        line = raw.strip()
        if line.startswith('"'):
            if not text:
                text_line = number
            content = line[1:]
            text.append(content[1:] if content.startswith(" ") else content)
            continue
        end_text()
        if line and not line.startswith("#"):
            items.append(ScriptItem("math", line, number))
    end_text()
    return items


def worksheet_from_script(script: str, path: str) -> Worksheet:
    """A new worksheet (see :meth:`Worksheet.new`) with the script's regions.
    Raises RepackError listing every line that doesn't parse."""
    ws = Worksheet.new(path)
    errors: List[str] = []
    last = None
    for item in parse_script(script):
        try:
            last = ws.add_text(item.content, after=last) if item.kind == "text" else ws.add_math(item.content, after=last)
        except RepackError as e:
            errors.append(f"line {item.line}: {e}")
    if errors:
        raise RepackError("\n".join(errors))
    return ws


def worksheet_to_script(ws: Worksheet) -> str:
    """The worksheet's top-level math and text regions as a script. Other
    regions (plots, ...) become comments; inline math stays in its text."""
    out: List[str] = []
    previous = ""
    for region in ws.regions():
        if region.get("parent_region_id") is not None:
            continue
        kind = region["type"]
        if kind == "text":
            if previous == "text":
                out.append("")  # keep consecutive text regions apart
            lines = region.get("text", "").split("\n") or [""]
            out += [f'" {line}'.rstrip() for line in lines]
        elif kind == "math":
            out.append(region.get("math_string", ""))
        else:
            out.append(f"# {kind} region {region['region_id']} (not part of a script)")
        previous = kind
    return "\n".join(out) + "\n"
