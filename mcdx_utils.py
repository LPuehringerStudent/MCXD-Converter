"""Shared utilities for MCDX conversion."""

import zipfile
import os
import shutil
from lxml import etree

# Mathcad / OPC namespaces
NS = {
    "": "http://schemas.mathsoft.com/worksheet50",
    "ws": "http://schemas.mathsoft.com/worksheet50",
    "ml": "http://schemas.mathsoft.com/math50",
    "u": "http://schemas.mathsoft.com/units10",
    "p": "http://schemas.mathsoft.com/provenance10",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
    "ve": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "xaml": "http://schemas.microsoft.com/winfx/2006/xaml/presentation",
    "opc_rels": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
}

# Reverse lookup: uri -> prefix
NS_REV = {v: k for k, v in NS.items()}

# Namespaces that must appear on the <worksheet> root element
WORKSHEET_NSMAP = {
    None: NS["ws"],
    "xsi": NS["xsi"],
    "ve": NS["ve"],
    "r": NS["r"],
    "ws": NS["ws"],
    "ml": NS["ml"],
    "u": NS["u"],
    "p": NS["p"],
}

MATH_NS = NS["ml"]
WS_NS = NS["ws"]
XAML_NS = NS["xaml"]


def parse_xml(xml_bytes: bytes) -> etree._Element:
    """Parse XML bytes into an lxml ElementTree."""
    return etree.fromstring(xml_bytes)


def to_xml_bytes(elem: etree._Element, declaration: bool = True, pretty: bool = True) -> bytes:
    """Serialize an lxml element to XML bytes."""
    xml_str = etree.tostring(elem, pretty_print=pretty, xml_declaration=declaration, encoding="UTF-8")
    return xml_str


def extract_mcdx(mcdx_path: str, dest_dir: str):
    """Extract a .mcdx ZIP archive to a directory."""
    os.makedirs(dest_dir, exist_ok=True)
    with zipfile.ZipFile(mcdx_path, "r") as z:
        z.extractall(dest_dir)


def create_mcdx(source_dir: str, mcdx_path: str):
    """Create a .mcdx ZIP archive from a directory."""
    with zipfile.ZipFile(mcdx_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, _dirs, files in os.walk(source_dir):
            for file in files:
                file_path = os.path.join(root, file)
                arcname = os.path.relpath(file_path, source_dir)
                zf.write(file_path, arcname)
