"""Validate .mcdx packages against the XML schemas that ship inside Mathcad Prime.

Prime embeds the XSDs for its file format (worksheet, math, settings, results,
document properties) as resources in ``Ptc.Core.dll``. They are read from the
user's own install, extracted once into a cache directory and never copied
anywhere else, so nothing of PTC's ends up in this repository.

Where the DLL is looked for, first match wins:

  MCDX_PTC_CORE   path to Ptc.Core.dll (used exclusively when set)
  WINEPREFIX, ~/.local/share/wineprefixes/*, ~/.wine
                  .../drive_c/Program Files/PTC/Mathcad Prime */Ptc.Core.dll
  %ProgramFiles%\\PTC\\Mathcad Prime *\\Ptc.Core.dll   (Windows)
"""

import functools
import glob
import hashlib
import io
import json
import os
import re
import shutil
import struct
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Union

from lxml import etree

XS_NS = "http://www.w3.org/2001/XMLSchema"
XML_NS = "http://www.w3.org/XML/1998/namespace"
CACHE_FORMAT = 1  # bump when the extracted layout changes

# libxml2 doesn't know the xml: namespace's attributes unless a schema declares
# them; Prime's schemas import it without a location.
_XML_XSD = b"""<?xml version="1.0" encoding="UTF-8"?>
<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"
           targetNamespace="http://www.w3.org/XML/1998/namespace">
  <xs:attribute name="lang" type="xs:language"/>
  <xs:attribute name="space">
    <xs:simpleType>
      <xs:restriction base="xs:NCName">
        <xs:enumeration value="default"/>
        <xs:enumeration value="preserve"/>
      </xs:restriction>
    </xs:simpleType>
  </xs:attribute>
  <xs:attribute name="base" type="xs:anyURI"/>
  <xs:attribute name="id" type="xs:ID"/>
</xs:schema>
"""


class SchemaUnavailable(Exception):
    """Prime's schemas can't be loaded (no install found, or an unreadable DLL)."""


@dataclass(frozen=True)
class SchemaIssue:
    part: str      # package part, e.g. mathcad/worksheet.xml
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.part}:{self.line}: {self.message}"


# -- finding the DLL ----------------------------------------------------------

def _candidates() -> Iterator[str]:
    prefixes = []
    if os.environ.get("WINEPREFIX"):
        prefixes.append(os.environ["WINEPREFIX"])
    prefixes += sorted(glob.glob(os.path.expanduser("~/.local/share/wineprefixes/*")))
    prefixes.append(os.path.expanduser("~/.wine"))
    roots = [os.path.join(p, "drive_c", "Program Files", "PTC") for p in prefixes]
    if sys.platform == "win32":
        roots.insert(0, os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "PTC"))
    for root in roots:
        # newest Prime first
        yield from sorted(glob.glob(os.path.join(root, "Mathcad Prime *", "Ptc.Core.dll")), reverse=True)


def find_core_dll() -> Optional[Path]:
    """Prime's Ptc.Core.dll, or None if there is no install to be found."""
    configured = os.environ.get("MCDX_PTC_CORE")
    if configured:
        return Path(configured) if os.path.isfile(configured) else None
    return next((Path(p) for p in _candidates() if os.path.isfile(p)), None)


# -- reading .NET manifest resources ------------------------------------------

def _manifest_resources(data: bytes) -> Iterator[bytes]:
    """Each embedded resource of a .NET assembly, in file order.

    The CLI header's Resources directory is a sequence of length-prefixed blobs,
    each starting on an 8-byte boundary. Names live in the metadata tables and
    aren't needed here: schemas are identified by their targetNamespace.
    """
    try:
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        if data[pe:pe + 4] != b"PE\0\0":
            raise ValueError("no PE signature")
        nsections, opt_size = struct.unpack_from("<H", data, pe + 6)[0], struct.unpack_from("<H", data, pe + 20)[0]
        opt = pe + 24
        magic = struct.unpack_from("<H", data, opt)[0]
        directories = opt + (96 if magic == 0x10B else 112)
        cli_rva = struct.unpack_from("<I", data, directories + 14 * 8)[0]
        if not cli_rva:
            raise ValueError("not a .NET assembly")
        sections = []
        for i in range(nsections):
            s = pe + 24 + opt_size + 40 * i
            vsize, va, rsize, raw = struct.unpack_from("<IIII", data, s + 8)
            sections.append((va, max(vsize, rsize), raw))

        def offset(rva: int) -> int:
            for va, size, raw in sections:
                if va <= rva < va + size:
                    return rva - va + raw
            raise ValueError(f"RVA {rva:#x} outside every section")

        cli = offset(cli_rva)
        res_rva, res_size = struct.unpack_from("<II", data, cli + 24)
        start = offset(res_rva) if res_rva else 0
    except (struct.error, ValueError) as e:
        raise SchemaUnavailable(f"not a readable .NET assembly: {e}") from None
    pos = 0
    while pos + 4 <= res_size:
        length = struct.unpack_from("<I", data, start + pos)[0]
        yield data[start + pos + 4:start + pos + 4 + length]
        pos = (pos + 4 + length + 7) & ~7


def _file_name(namespace: str) -> str:
    """worksheet50.xsd for http://schemas.mathsoft.com/worksheet50 etc."""
    parts = [p for p in re.split(r"[/:]+", namespace) if p]
    name = parts[-1]
    if re.fullmatch(r"[\d.]+", name) and len(parts) > 1:  # .../elements/1.1/
        name = f"{parts[-2]}-{name}"
    return re.sub(r"[^A-Za-z0-9.-]+", "_", name) + ".xsd"


def _extract(dll_bytes: bytes, target: Path) -> None:
    schemas: Dict[str, etree._Element] = {}
    for blob in _manifest_resources(dll_bytes):
        try:
            root = etree.fromstring(blob)
        except etree.XMLSyntaxError:
            continue
        if root.tag == f"{{{XS_NS}}}schema" and root.get("targetNamespace"):
            # Older copies of a few schemas (Prime 1.x layout) come first in the
            # assembly; the later copy is the one the current format uses.
            schemas[root.get("targetNamespace")] = root
    if f"http://schemas.mathsoft.com/worksheet50" not in schemas:
        raise SchemaUnavailable("no worksheet schema found in Ptc.Core.dll")
    names: Dict[str, str] = {}
    for ns in schemas:
        name = _file_name(ns)
        while name in names.values():
            name = name[:-4] + "_.xsd"
        names[ns] = name
    tmp = Path(tempfile.mkdtemp(prefix=".extract-", dir=target.parent))
    try:
        (tmp / "xml.xsd").write_bytes(_XML_XSD)
        for ns, root in schemas.items():
            for imp in root.iter(f"{{{XS_NS}}}import"):
                other = imp.get("namespace")
                if other in names:
                    imp.set("schemaLocation", names[other])
                elif other == XML_NS:
                    imp.set("schemaLocation", "xml.xsd")
            (tmp / names[ns]).write_bytes(etree.tostring(root, xml_declaration=True, encoding="UTF-8"))
        (tmp / "index.json").write_text(json.dumps(names, indent=1, sort_keys=True))
        try:
            os.replace(tmp, target)
        except OSError:  # another process got there first
            if not (target / "index.json").exists():
                raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _cache_root() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or (
        os.environ.get("LOCALAPPDATA") if sys.platform == "win32" else None) or os.path.expanduser("~/.cache")
    return Path(base) / "mcdx" / "schemas"


def schema_dir(dll: Union[str, os.PathLike, None] = None) -> Path:
    """Directory with Prime's schemas extracted from ``dll`` (default: the
    installed one), extracting them on first use."""
    if dll is None:
        dll = find_core_dll()
        if dll is None:
            configured = os.environ.get("MCDX_PTC_CORE")
            raise SchemaUnavailable(
                f"MCDX_PTC_CORE={configured}: no such Ptc.Core.dll" if configured else
                "no Mathcad Prime install found (Ptc.Core.dll); set MCDX_PTC_CORE to its path")
    try:
        data = Path(dll).read_bytes()
    except OSError as e:
        raise SchemaUnavailable(f"can't read {dll}: {e.strerror}") from None
    target = _cache_root() / f"{hashlib.sha256(data).hexdigest()[:16]}-v{CACHE_FORMAT}"
    if not (target / "index.json").exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        _extract(data, target)
    return target


@functools.lru_cache(maxsize=None)
def _index(directory: str) -> Dict[str, str]:
    return json.loads(Path(directory, "index.json").read_text())


@functools.lru_cache(maxsize=None)
def _schema(directory: str, name: str) -> etree.XMLSchema:
    return etree.XMLSchema(etree.parse(os.path.join(directory, name)))


# -- validating ---------------------------------------------------------------

def validate_parts(parts: Dict[str, bytes], dll: Union[str, os.PathLike, None] = None) -> List[SchemaIssue]:
    """Validate every XML part whose root namespace has a Prime schema.
    Parts without one (relationships, content types, XAML) are skipped."""
    directory = str(schema_dir(dll))
    index = _index(directory)
    issues: List[SchemaIssue] = []
    for name, data in parts.items():
        if not name.endswith(".xml"):
            continue
        try:
            doc = etree.fromstring(data)
        except etree.XMLSyntaxError as e:
            issues.append(SchemaIssue(name, e.lineno or 0, f"not well-formed XML: {e.msg}"))
            continue
        schema_file = index.get(etree.QName(doc).namespace)
        if schema_file is None:
            continue
        schema = _schema(directory, schema_file)
        if not schema.validate(doc):
            issues += [SchemaIssue(name, e.line, e.message) for e in schema.error_log]
    return issues


def validate_package(source: Union[str, os.PathLike, bytes],
                     dll: Union[str, os.PathLike, None] = None) -> List[SchemaIssue]:
    """Validate an .mcdx file (path or bytes) against Prime's schemas.
    Returns the problems found; an empty list means it is valid."""
    if isinstance(source, bytes):
        source = io.BytesIO(source)
    with zipfile.ZipFile(source) as z:
        parts = {n: z.read(n) for n in z.namelist() if n.endswith(".xml")}
    return validate_parts(parts, dll)
