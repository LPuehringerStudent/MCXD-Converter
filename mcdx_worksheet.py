"""Worksheet: read and edit a Mathcad Prime .mcdx in memory.

    ws = Worksheet.open("sheet.mcdx")
    ws.regions()                      # list of region dicts (as in worksheet.yaml)
    ws.set_math("11", "N := [[1], [2]]")
    new_id = ws.add_math("z := 5", after="11")
    ws.save("sheet-edited.mcdx")

    Worksheet.new("fresh.mcdx")       # blank worksheet, written by save()

Guarantees:
- Unedited content is kept verbatim. Saving an unedited worksheet writes the
  original file bytes.
- Edited math keeps the original's identifier labels, even across repeated
  edits.
- Invalid math raises RepackError, and the worksheet is left unchanged.
- ZIP entries keep their order and compression.
"""

import copy
import io
import os
from math import ceil
import tempfile
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from lxml import etree

from mcdx_regions import (
    RepackError,
    all_regions,
    defined_functions,
    dict_to_region,
    math_from_string,
    parent_region,
    plain_attrs,
    region_to_dict,
    worksheet_root,
    _make_xaml_flowdoc,
    edited_flowdoc,
)
from mcdx_blank import blank_package
from mcdx_layout import math_size, text_size, text_width, value_heights
from mcdx_utils import WS_NS, XAML_NS, parse_xml, to_xml_bytes
from mcdx_xaml import document_lookup, text_lookup

WORKSHEET_XML = "mathcad/worksheet.xml"

# Placement of new regions, in Prime's units (1/96 inch). Prime's own layout
# puts regions on a 5 mm grid; new ones go to the first grid line at least
# NEW_REGION_GAP below the region above.
GRID = 96 / 2.54 * 0.5
NEW_REGION_GAP = 4.0


def _num(value: float) -> str:
    return repr(round(value, 6))


def _ws(tag: str) -> str:
    return f"{{{WS_NS}}}{tag}"


class Worksheet:
    """An open .mcdx worksheet. Use :meth:`open` to create one."""

    def __init__(self, path: str, data: bytes, entries: List[Tuple[zipfile.ZipInfo, bytes]], root: etree._Element):
        self.path = path
        self._data = data
        self._entries = entries
        self._root = root
        self._originals: Dict[str, Optional[etree._Element]] = {}
        parts = {info.filename: d for info, d in entries}
        self._text_lookup = text_lookup(parts.get)
        self._document_lookup = document_lookup(parts.get)
        self._max_id = max((int(r.get("region-id")) for r in all_regions(root)
                            if (r.get("region-id") or "").isdigit()), default=-1)
        self._modified = False  # tree differs from the file that was opened
        self.dirty = False      # edits not saved yet

    # -- loading ----------------------------------------------------------

    @classmethod
    def new(cls, path: str) -> "Worksheet":
        """An empty worksheet (Prime's default settings) that :meth:`save`
        writes to ``path``. Nothing is written until then."""
        ws = cls.from_bytes(blank_package(), path)
        ws.dirty = True
        return ws

    @classmethod
    def open(cls, path: str) -> "Worksheet":
        with open(path, "rb") as f:
            data = f.read()
        return cls.from_bytes(data, path)

    @classmethod
    def from_bytes(cls, data: bytes, path: str) -> "Worksheet":
        """A worksheet from .mcdx bytes; ``path`` is where :meth:`save` writes by default."""
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                entries = [(info, z.read(info.filename)) for info in z.infolist()]
        except zipfile.BadZipFile:
            raise ValueError(f"{path}: not a Mathcad Prime .mcdx file (not a ZIP archive)") from None
        worksheet = next((d for info, d in entries if info.filename == WORKSHEET_XML), None)
        if worksheet is None:
            raise ValueError(f"{path}: no {WORKSHEET_XML} inside, not a Mathcad Prime worksheet")
        return cls(path, data, entries, parse_xml(worksheet))

    # -- reading ----------------------------------------------------------

    def regions(self, include_xml: bool = False) -> List[Dict[str, Any]]:
        """All regions in document order (nested inline math included).
        ``include_xml`` adds each region's ``original_xml`` (as in worksheet.yaml)."""
        if include_xml:
            return [region_to_dict(r, self._text_lookup) for r in all_regions(self._root)]
        return [self._as_dict(r) for r in all_regions(self._root)]

    def worksheet_attributes(self) -> Dict[str, str]:
        """The worksheet root's plain attributes (as in worksheet.yaml)."""
        return plain_attrs(self._root)

    def region(self, rid: str) -> Dict[str, Any]:
        return self._as_dict(self._find(rid))

    def _as_dict(self, region: etree._Element) -> Dict[str, Any]:
        d = region_to_dict(region, self._text_lookup)
        d.pop("original_xml", None)
        return d

    def _find(self, rid: str) -> etree._Element:
        rid = str(rid)
        for r in all_regions(self._root):
            if r.get("region-id") == rid:
                return r
        raise KeyError(f"no region with id {rid!r}")

    # -- editing ----------------------------------------------------------

    def set_math(self, rid: str, text: str) -> None:
        """Replace a math region's content with parsed ``text``."""
        region = self._find(rid)
        math = region.find(_ws("math"))
        if math is None:
            raise ValueError(f"region {rid} is not a math region")
        rid = str(rid)
        if rid not in self._originals:
            self._originals[rid] = copy.deepcopy(math[0]) if len(math) else None
        original = self._originals[rid]
        tag = etree.QName(original).localname if original is not None else ""
        new = self._parse(text, tag, original)
        for child in list(math):
            math.remove(child)
        math.append(new)
        math.attrib.pop("resultRef", None)  # stale; Prime recalculates
        self._touch()

    def set_text(self, rid: str, text: str) -> None:
        """Replace a text region's text (one paragraph per line). Lines and
        characters that stay keep their formatting (bold, italic, ...); new
        ones take the formatting next to them. Nested inline-math regions stay."""
        region = self._find(rid)
        text_el = region.find(_ws("text"))
        if text_el is None:
            raise ValueError(f"region {rid} is not a text region")
        fd = text_el.find(f"{{{XAML_NS}}}FlowDocument")
        idref = text_el.get("item-idref")
        new_fd = edited_flowdoc(text, fd, self._document_lookup(idref) if idref else None)
        if fd is not None:
            text_el.replace(fd, new_fd)
        else:
            text_el.insert(0, new_fd)
        self._touch()

    def add_math(self, text: str, after: Optional[str] = None) -> str:
        """Add a math region and return its id.

        It goes below ``after`` (or below the last region). If ``after`` is
        inline math inside a text region, the new region goes after that text
        region, at the top level.
        """
        math_inner = self._parse(text, "", None)
        values = value_heights(m[0] for m in self._root.iter(_ws("math")) if len(m))
        region = self._new_region(after, math_size(math_inner, values))
        etree.SubElement(region, _ws("math")).append(math_inner)
        return region.get("region-id")

    def add_text(self, text: str, after: Optional[str] = None, like: Optional[str] = None) -> str:
        """Add a text region (one paragraph per line) and return its id.

        Placed like :meth:`add_math`. ``like`` is the id of a text region whose
        formatting (font, colours, width, text block) the new one copies;
        without it the text gets Prime's default formatting.
        """
        text_attrs: Dict[str, str] = {}
        fd_attrs: Optional[Dict[str, str]] = None
        width = left = None
        if like is not None:
            model = self._find(like)
            model_text = model.find(_ws("text"))
            if model_text is None:
                raise ValueError(f"region {like} is not a text region")
            fd = model_text.find(f"{{{XAML_NS}}}FlowDocument")
            fd_attrs = dict(fd.attrib) if fd is not None else None
            if model_text.get("is-text-block"):
                text_attrs["is-text-block"] = model_text.get("is-text-block")
            width, left = model.get("width"), model.get("left")
        flowdoc = _make_xaml_flowdoc(text, fd_attrs)
        if width is None:
            width = _num(text_width(flowdoc))
        region = self._new_region(after, text_size(flowdoc, float(width)), width=width, left=left)
        text_el = etree.SubElement(region, _ws("text"))
        for key, value in text_attrs.items():
            text_el.set(key, value)
        text_el.append(flowdoc)
        return region.get("region-id")

    def _new_region(self, after: Optional[str], size: Tuple[float, float], width: Optional[str] = None,
                    left: Optional[str] = None) -> etree._Element:
        """An empty top-level region with a fresh id and estimated ``size``
        (actualWidth, actualHeight), inserted below ``after`` (or the last
        region); nested ``after`` resolves to its top-level parent."""
        regions_el = self._root.find(_ws("regions"))
        if regions_el is None:
            regions_el = etree.SubElement(self._root, _ws("regions"))
        if after is not None:
            anchor = self._find(after)
            while parent_region(anchor) is not None:
                anchor = parent_region(anchor)
        else:
            anchor = regions_el[-1] if len(regions_el) else None

        new_id = str(self._max_id + 1)
        region = etree.Element(_ws("region"))
        region.set("region-id", new_id)
        if anchor is not None:
            bottom = float(anchor.get("top", "0")) + float(anchor.get("actualHeight", "0")) + NEW_REGION_GAP
            top = ceil(bottom / GRID - 1e-6) * GRID
            left = left or anchor.get("left", "0")
        else:
            top, left = GRID, left or "0"
        if width is not None:
            region.set("width", width)
        region.set("actualWidth", _num(size[0]))
        region.set("actualHeight", _num(size[1]))
        region.set("top", _num(top))
        region.set("left", left)

        self._make_room(regions_el, float(anchor.get("top", "0")) if anchor is not None else top, top, size[1])
        if anchor is not None:
            anchor.addnext(region)
        else:
            regions_el.append(region)
        self._max_id += 1
        self._touch()
        return region

    @staticmethod
    def _make_room(regions_el: etree._Element, anchor_top: float, top: float, height: float) -> None:
        """Push the regions that start below the anchor's top down (in whole
        grid steps, so they stay on Prime's grid) if a region of ``height``
        placed at ``top`` would reach into them, like Prime does when content
        is inserted. Regions beside the anchor (same top) stay."""
        below = [r for r in regions_el if float(r.get("top", "0")) > anchor_top + 1e-6]
        if not below:
            return
        needed = top + height + NEW_REGION_GAP
        first = min(float(r.get("top", "0")) for r in below)
        if first >= needed:
            return
        shift = ceil((needed - first) / GRID - 1e-6) * GRID
        for r in below:
            r.set("top", _num(float(r.get("top", "0")) + shift))

    def delete(self, rid: str) -> None:
        """Delete a region (and any regions nested inside it).

        Inline math inside a text region can't be deleted on its own: Prime
        refuses to open a worksheet where the text lost one of its inline
        regions. Delete or rewrite the whole text region instead.
        """
        region = self._find(rid)
        parent = parent_region(region)
        if parent is not None:
            raise ValueError(
                f"region {rid} is inline math inside text region {parent.get('region-id')}; "
                "delete the text region instead"
            )
        region.getparent().remove(region)
        self._touch()

    def _parse(self, text: str, tag: str, original: Optional[etree._Element]) -> etree._Element:
        own = defined_functions(m[0] for m in self._root.iter(_ws("math")) if len(m))
        try:
            return math_from_string(text, tag, original, own)
        except Exception as e:
            raise RepackError(f"cannot parse math string {text!r}: {e}") from e

    def apply_regions(self, regions_data: List[Dict[str, Any]], worksheet_attrs: Dict[str, Any],
                      allow_fallback: bool = False) -> int:
        """Make the worksheet match an edited region list (worksheet.yaml).

        Regions whose dict still matches are kept verbatim; in edited ones,
        every part that wasn't edited comes from the original (see
        ``dict_to_region``). The list's order is the new top-level order;
        regions left out are deleted. Nested regions (inline math) stay inside
        their parent. Returns the number of edited regions. Raises RepackError
        listing every region that can't be built; the worksheet is then unchanged.
        """
        base = {r.get("region-id"): r for r in all_regions(self._root)}
        own = defined_functions(m[0] for m in self._root.iter(_ws("math")) if len(m))
        nested_ids = {rid for rid, r in base.items() if parent_region(r) is not None}
        built: List[Tuple[str, etree._Element, bool]] = []
        errors: List[str] = []
        for data in regions_data:
            rid = data.get("region_id")
            orig = base.get(str(rid)) if rid is not None else None
            try:
                region, changed = dict_to_region(data, orig, allow_fallback, self._text_lookup,
                                                 self._document_lookup, own)
            except RepackError as e:
                errors.append(f"region {rid}: {e}")
                continue
            built.append((str(rid), region, changed))
        if errors:
            raise RepackError("\n".join(errors))

        n_changed = sum(changed for _rid, _region, changed in built)
        unchanged = (
            n_changed == 0
            and [rid for rid, _r, _c in built] == [r.get("region-id") for r in all_regions(self._root)]
            and {k: str(v) for k, v in worksheet_attrs.items()} == plain_attrs(self._root)
        )
        if unchanged:
            return 0

        root = worksheet_root(self._root, worksheet_attrs)
        regions_el = root.find(_ws("regions"))
        if regions_el is None:
            regions_el = etree.SubElement(root, _ws("regions"))
        for child in list(regions_el):
            regions_el.remove(child)
        # Top-level regions go into <regions>. Nested ones are already inside
        # their parent's copy; swap in the edited ones, drop the removed ones.
        for rid, region, _changed in built:
            if rid not in nested_ids:
                regions_el.append(region)
        placed = {r.get("region-id"): r for r in all_regions(root)}
        for rid, region, changed in built:
            if rid in nested_ids and changed and rid in placed:
                placed[rid].getparent().replace(placed[rid], region)
        kept = {rid for rid, _r, _c in built}
        for r in all_regions(root):
            if r.get("region-id") in nested_ids and r.get("region-id") not in kept:
                r.getparent().remove(r)
        self._root = root
        self._max_id = max([self._max_id] + [int(r.get("region-id")) for r in all_regions(root)
                                             if (r.get("region-id") or "").isdigit()])
        self._touch()
        return n_changed

    def _touch(self) -> None:
        self._modified = True
        self.dirty = True

    # -- saving -----------------------------------------------------------

    def to_bytes(self) -> bytes:
        """The .mcdx file as bytes."""
        if not self._modified:
            return self._data
        root = worksheet_root(copy.deepcopy(self._root), plain_attrs(self._root))
        worksheet = to_xml_bytes(root, declaration=False, pretty=False)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for info, data in self._entries:
                z.writestr(info, worksheet if info.filename == WORKSHEET_XML else data)
        return buf.getvalue()

    def save(self, out_path: Optional[str] = None, overwrite: bool = False) -> str:
        """Write the worksheet to ``out_path`` (default: its current path).

        Like "Save As", saving to another path makes that the worksheet's path,
        so later saves never go back to the source. Writing over an existing
        file, the source included, needs ``overwrite=True``. Returns the path written.
        """
        target = out_path or self.path
        if os.path.exists(target) and not overwrite:
            raise FileExistsError(f"{target} already exists; pass overwrite=True to replace it")
        data = self.to_bytes()
        directory = os.path.dirname(os.path.abspath(target))
        if os.path.exists(target):
            mode = os.stat(target).st_mode & 0o777
        else:
            umask = os.umask(0)
            os.umask(umask)
            mode = 0o666 & ~umask
        fd, tmp = tempfile.mkstemp(dir=directory, suffix=".mcdx.tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.chmod(tmp, mode)
            os.replace(tmp, target)
        except BaseException:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        self.path = target
        self.dirty = False
        return target
