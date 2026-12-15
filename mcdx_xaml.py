"""Text of Prime text regions.

Prime stores a text region's content in a separate XAML package
(``mathcad/xaml/FlowDocumentN.XamlPackage``, itself a ZIP holding
``Xaml/Document.xaml``), linked from the region's ``item-idref`` through
``mathcad/_rels/worksheet.xml.rels``. The ``FlowDocument`` inside
worksheet.xml is usually an empty style placeholder.

Tested in Prime 12: if that placeholder has content, Prime uses it instead of
the package and writes it back into the package on save, formatting (bold,
italic, ...) included. Editing text therefore only needs to fill the
placeholder; reading needs the package. ``edit_paragraphs`` keeps the
formatting of what an edit didn't touch.
"""

import copy
import io
import zipfile
from typing import Callable, Dict, Optional

from lxml import etree

WORKSHEET_RELS = "mathcad/_rels/worksheet.xml.rels"
_RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_XAML_NS = "http://schemas.microsoft.com/winfx/2006/xaml/presentation"

TextLookup = Callable[[str], Optional[str]]


def flowdocument_targets(rels_xml: bytes) -> Dict[str, str]:
    """Relationship id -> package part name (without leading '/')."""
    root = etree.fromstring(rels_xml)
    return {
        rel.get("Id"): rel.get("Target", "").lstrip("/")
        for rel in root.iter(f"{{{_RELS_NS}}}Relationship")
        if rel.get("Target", "").endswith(".XamlPackage")
    }


def flowdocument_text(doc: etree._Element) -> str:
    """Plain text of a FlowDocument: one line per block, runs concatenated.
    Text directly inside a block (as this tool writes it) counts too."""
    lines = []
    for block in doc:
        parts = [block.text] if block.text and block.text.strip() else []
        for el in block.iter():
            if etree.QName(el).localname == "LineBreak":
                parts.append("\n")
            elif el.text and el is not block:
                parts.append(el.text)
            if el is not block and el.tail and el.getparent() is not block:
                parts.append(el.tail)
        lines.append("".join(parts))
    return "\n".join(lines)


def xaml_package_text(package: bytes) -> str:
    """Plain text of a XAML package: one line per block, runs concatenated."""
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        doc = etree.fromstring(z.read("Xaml/Document.xaml"))
    return flowdocument_text(doc)


def text_lookup(read_part: Callable[[str], Optional[bytes]]) -> TextLookup:
    """Build an ``item-idref -> text`` lookup from a part reader.

    ``read_part(name)`` returns a package part's bytes, or None if missing.
    """
    rels = read_part(WORKSHEET_RELS)
    targets = flowdocument_targets(rels) if rels else {}
    cache: Dict[str, Optional[str]] = {}

    def lookup(item_idref: str) -> Optional[str]:
        if item_idref not in cache:
            part = targets.get(item_idref)
            data = read_part(part) if part else None
            try:
                cache[item_idref] = xaml_package_text(data) if data else None
            except (zipfile.BadZipFile, KeyError, etree.XMLSyntaxError):
                cache[item_idref] = None
        return cache[item_idref]

    return lookup


# -- editing text without losing its formatting --------------------------------

_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_INLINE_WRAPPERS = {"Bold", "Italic", "Underline", "Span"}
# Prime writes style="Normal" on runs in its packages, but drops the whole
# region (silently) when the placeholder has it; it adds it back on save.
_PACKAGE_ONLY_ATTRIBUTES = {"style"}


def _for_placeholder(el: etree._Element) -> etree._Element:
    """A copy of a package element that Prime accepts in the placeholder."""
    el = copy.deepcopy(el)
    for e in el.iter():
        for name in _PACKAGE_ONLY_ATTRIBUTES:
            e.attrib.pop(name, None)
    return el


def xaml_package_document(package: bytes) -> etree._Element:
    """The content element (a ``Section``) of a XAML package."""
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        return etree.fromstring(z.read("Xaml/Document.xaml"))


def document_lookup(read_part: Callable[[str], Optional[bytes]]) -> Callable[[str], Optional[etree._Element]]:
    """Like :func:`text_lookup`, but ``item-idref -> content element``."""
    rels = read_part(WORKSHEET_RELS)
    targets = flowdocument_targets(rels) if rels else {}

    def lookup(item_idref: str) -> Optional[etree._Element]:
        part = targets.get(item_idref)
        data = read_part(part) if part else None
        try:
            return xaml_package_document(data) if data else None
        except (zipfile.BadZipFile, KeyError, etree.XMLSyntaxError):
            return None

    return lookup


def _segments(paragraph: etree._Element) -> Optional[list]:
    """(text, chain) for each run of a paragraph, where chain is the tuple of
    (tag, attributes) from the paragraph down to the run. None if the paragraph
    holds anything but runs and Bold/Italic/Underline/Span around them."""
    out: list = []
    if paragraph.text and paragraph.text.strip():
        out.append((paragraph.text, (("Run", ()),)))

    def walk(el: etree._Element, chain: tuple) -> bool:
        name = etree.QName(el).localname
        link = (name, tuple(sorted((k, v) for k, v in el.attrib.items() if k not in _PACKAGE_ONLY_ATTRIBUTES)))
        if name == "Run":
            if len(el):
                return False
            out.append((el.text or "", chain + (link,)))
        elif name in _INLINE_WRAPPERS:
            if el.text and el.text.strip():
                return False
            if not all(walk(c, chain + (link,)) for c in el if isinstance(c.tag, str)):
                return False
        else:
            return False
        return not (el.tail and el.tail.strip())

    if not all(walk(c, ()) for c in paragraph if isinstance(c.tag, str)):
        return None
    return out


def _build(chain: tuple, text: str) -> etree._Element:
    outer = None
    parent = None
    for name, attrs in chain:
        el = etree.Element(f"{{{_XAML_NS}}}{name}")
        for k, v in attrs:
            el.set(k, v)
        if parent is None:
            outer = el
        else:
            parent.append(el)
        parent = el
    parent.text = text
    return outer


def _edit_paragraph(old: etree._Element, new_text: str) -> etree._Element:
    """``old`` with its text changed to ``new_text``: unchanged characters keep
    their run's formatting, inserted ones take the formatting next to them."""
    import difflib

    segments = _segments(old)
    para = etree.Element(old.tag, attrib={k: v for k, v in old.attrib.items() if k not in _PACKAGE_ONLY_ATTRIBUTES})
    if segments is None or not segments:
        para.text = new_text
        return para
    old_text = "".join(text for text, _ in segments)
    owner = [chain for text, chain in segments for _ in text]
    chains: list = []
    matcher = difflib.SequenceMatcher(None, old_text, new_text, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            chains += owner[i1:i2]
        elif op in ("replace", "insert"):
            k = i1 if op == "replace" or i1 == 0 else i1 - 1
            chains += [owner[min(k, len(owner) - 1)]] * (j2 - j1)
    start = 0
    for i in range(1, len(new_text) + 1):
        if i == len(new_text) or chains[i] != chains[start]:
            para.append(_build(chains[start], new_text[start:i]))
            start = i
    return para


def edit_paragraphs(old_blocks: list, new_text: str) -> list:
    """New paragraphs for ``new_text`` (one per line), reusing ``old_blocks``:
    unchanged lines are copied with their formatting, edited lines keep the
    formatting of the characters that stayed, new lines are plain. A line
    counts as edited when it is at least half like the old line it replaces."""
    import difflib

    old_lines = [flowdocument_text(_wrap(b)) for b in old_blocks]
    new_lines = new_text.split("\n")
    out: list = []
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            out += [_for_placeholder(b) for b in old_blocks[i1:i2]]
        elif op == "replace":
            candidates = [k for k in range(i1, i2) if etree.QName(old_blocks[k]).localname == "Paragraph"]
            for line in new_lines[j1:j2]:
                scored = [(difflib.SequenceMatcher(None, old_lines[k], line, autojunk=False).ratio(), k)
                          for k in candidates]
                best = max(scored, default=(0.0, None))
                if best[1] is not None and best[0] >= 0.5:
                    out.append(_edit_paragraph(old_blocks[best[1]], line))
                else:
                    out.append(_plain_paragraph(line))
        elif op == "insert":
            out += [_plain_paragraph(line) for line in new_lines[j1:j2]]
    return out


def _wrap(block: etree._Element) -> etree._Element:
    doc = etree.Element(f"{{{_XAML_NS}}}FlowDocument")
    doc.append(copy.deepcopy(block))
    return doc


def _plain_paragraph(line: str) -> etree._Element:
    para = etree.Element(f"{{{_XAML_NS}}}Paragraph")
    para.text = line
    return para
