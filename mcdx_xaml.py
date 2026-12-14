"""Text of Prime text regions.

Prime stores a text region's content in a separate XAML package
(``mathcad/xaml/FlowDocumentN.XamlPackage``, itself a ZIP holding
``Xaml/Document.xaml``), linked from the region's ``item-idref`` through
``mathcad/_rels/worksheet.xml.rels``. The ``FlowDocument`` inside
worksheet.xml is usually an empty style placeholder.

Tested in Prime 12: if that placeholder has content, Prime uses it instead of
the package and writes it back into the package on save. Editing text
therefore only needs to fill the placeholder; reading needs the package.
"""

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
