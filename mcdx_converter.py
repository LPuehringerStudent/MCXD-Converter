#!/usr/bin/env python3
"""MCDX Converter - unpack and repack Mathcad Prime .mcdx files for editing."""

import argparse
import base64
import copy
import os
import shutil
import sys
import tempfile
import zipfile
from typing import Any, Dict, List, Optional, Tuple

import yaml
from lxml import etree

from mcdx_utils import (
    MATH_NS,
    WS_NS,
    XAML_NS,
    WORKSHEET_NSMAP,
    create_mcdx,
    extract_mcdx,
    parse_xml,
    to_xml_bytes,
)
from math_notation import mathml_to_string, string_to_mathml, transfer_id_attributes


def _get_text_from_xaml(elem: etree._Element) -> str:
    """Extract plain text from a XAML FlowDocument element."""
    return "".join(elem.itertext())


def _make_xaml_flowdoc(text: str, attrs: Optional[Dict[str, str]] = None) -> etree._Element:
    """Create a XAML FlowDocument element with the given text."""
    nsmap = {None: XAML_NS}
    fd = etree.Element(f"{{{XAML_NS}}}FlowDocument", nsmap=nsmap)
    if attrs:
        for k, v in attrs.items():
            fd.set(k, v)
    if text:
        para = etree.SubElement(fd, f"{{{XAML_NS}}}Paragraph")
        para.text = text
    return fd


def _region_to_dict(region: etree._Element) -> Dict[str, Any]:
    """Convert a worksheet region to an editable dictionary."""
    result: Dict[str, Any] = {
        "type": "unknown",
        "region_id": region.get("region-id"),
        "attributes": dict(region.attrib),
    }

    # Remove namespace-polluted attributes for cleanliness
    for key in list(result["attributes"].keys()):
        if "}" in key:
            del result["attributes"][key]

    parent = _parent_region(region)
    if parent is not None:
        # Inline math inside a text region; informational, repack keeps it there.
        result["parent_region_id"] = parent.get("region-id")

    math = region.find(f"{{{WS_NS}}}math")
    text = region.find(f"{{{WS_NS}}}text")
    plot = region.find(f"{{{WS_NS}}}plot")

    if math is not None:
        result["type"] = "math"
        result["result_ref"] = math.get("resultRef")
        if len(math) > 0:
            math_inner = math[0]
            mtag = math_inner.tag.split('}')[-1] if '}' in math_inner.tag else math_inner.tag
            result["math_tag"] = mtag
            try:
                result["math_string"] = mathml_to_string(math_inner)
            except Exception as e:
                result["math_string"] = f"# ERROR: {e}"
            # Preserve original XML for round-trip fallback
            result["original_xml"] = base64.b64encode(
                to_xml_bytes(math_inner, declaration=False, pretty=False)
            ).decode("ascii")
        else:
            result["math_string"] = ""
            result["original_xml"] = ""
            result["math_tag"] = ""

    elif text is not None:
        result["type"] = "text"
        result["item_idref"] = text.get("item-idref")
        result["is_text_block"] = text.get("is-text-block")
        fd = text.find(f"{{{XAML_NS}}}FlowDocument")
        if fd is not None:
            result["text"] = _get_text_from_xaml(fd)
            # Preserve original FlowDocument XML
            result["original_xml"] = base64.b64encode(
                to_xml_bytes(fd, declaration=False, pretty=False)
            ).decode("ascii")
        else:
            result["text"] = ""
            result["original_xml"] = ""

    elif plot is not None:
        result["type"] = "plot"
        result["description"] = _describe_plot(plot)
        result["original_xml"] = base64.b64encode(
            to_xml_bytes(plot, declaration=False, pretty=False)
        ).decode("ascii")

    else:
        # Unknown region type - preserve as-is
        result["original_xml"] = base64.b64encode(
            to_xml_bytes(region, declaration=False, pretty=False)
        ).decode("ascii")

    return result


def _parent_region(region: etree._Element) -> Optional[etree._Element]:
    """The region this one is nested in (inline math lives in ``text/regions``)."""
    return next(region.iterancestors(f"{{{WS_NS}}}region"), None)


def _describe_plot(plot: etree._Element) -> str:
    """Generate a human-readable description of a plot region."""
    lines = []
    tag = plot.tag.split("}")[-1] if "}" in plot.tag else plot.tag
    lines.append(f"Plot type: {tag}")
    for child in plot:
        ctag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
        lines.append(f"  {ctag}: {dict(child.attrib)}")
    return "\n".join(lines)


class RepackError(Exception):
    """An edited region could not be turned back into Mathcad XML."""


# YAML keys that carry fallback data rather than editable content.
_FALLBACK_KEYS = {"original_xml", "parent_region_id"}


def _editable_view(data: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in data.items() if k not in _FALLBACK_KEYS}


def _decode_original(data: Dict[str, Any]) -> Optional[etree._Element]:
    b64 = data.get("original_xml") or ""
    if not b64:
        return None
    try:
        return parse_xml(base64.b64decode(b64))
    except Exception as e:
        print(f"  Warning: Failed to decode original_xml of region {data.get('region_id')}: {e}")
        return None


def _original_part(rtype: str, data: Dict[str, Any], orig: Optional[etree._Element]) -> Optional[etree._Element]:
    """Return a copy of the region's original content element.

    Prefer the region from the unpacked worksheet.xml (exact original); fall
    back to the base64 ``original_xml`` stored in the YAML.
    """
    if orig is not None:
        if rtype == "math":
            m = orig.find(f"{{{WS_NS}}}math")
            if m is not None and len(m) > 0:
                return copy.deepcopy(m[0])
        elif rtype == "text":
            fd = orig.find(f"{{{WS_NS}}}text/{{{XAML_NS}}}FlowDocument")
            if fd is not None:
                return copy.deepcopy(fd)
        elif rtype == "plot":
            pl = orig.find(f"{{{WS_NS}}}plot")
            if pl is not None:
                return copy.deepcopy(pl)
        else:
            return copy.deepcopy(orig)
    return _decode_original(data)


def math_from_string(
    math_str: str, math_tag: str = "", original: Optional[etree._Element] = None
) -> etree._Element:
    """Build a region's math element from its text notation.

    ``original`` is the region's previous math element; identifier labels are
    carried over from it. Raises on parse errors.
    """
    math_inner = string_to_mathml(math_str)
    if original is not None:
        transfer_id_attributes(math_inner, original)
    # Wrap eval regions that contain simple expressions
    if math_tag == "eval" and math_inner.tag != f"{{{MATH_NS}}}eval":
        eval_el = etree.Element(f"{{{MATH_NS}}}eval")
        eval_el.append(math_inner)
        uo = etree.SubElement(eval_el, f"{{{MATH_NS}}}unitOverride")
        uo.append(etree.Element(f"{{{MATH_NS}}}placeholder"))
        math_inner = eval_el
    return math_inner


def _dict_to_region(
    data: Dict[str, Any],
    orig: Optional[etree._Element] = None,
    allow_fallback: bool = False,
) -> Tuple[etree._Element, bool]:
    """Convert a region dictionary back to an XML element.

    ``orig`` is the region with the same id in the unpacked worksheet.xml, if
    any. Returns ``(element, changed)``: unchanged regions are copied verbatim
    from ``orig``; for edited regions, every part that was not edited is still
    taken from the original.

    Raises RepackError if an edited math string cannot be parsed, unless
    ``allow_fallback`` is set and original XML exists to fall back to.
    """
    if orig is not None and _editable_view(_region_to_dict(orig)) == _editable_view(data):
        return copy.deepcopy(orig), False

    rtype = data.get("type", "unknown")
    original = _original_part(rtype, data, orig)

    if rtype == "unknown":
        # original_xml holds the whole region; it is not editable.
        if original is None:
            raise RepackError("unknown region type without original XML")
        return original, orig is None

    # Default namespace, like Prime (the root also binds "ws" to it).
    region = etree.Element(f"{{{WS_NS}}}region", nsmap={None: WS_NS})
    if orig is not None:
        # Namespaced attributes are not exported to YAML; keep them.
        for k, v in orig.attrib.items():
            if "}" in k:
                region.set(k, v)
    attrs = dict(data.get("attributes", {}))
    if "region_id" in data:
        attrs["region-id"] = str(data["region_id"])
    for k, v in attrs.items():
        region.set(k, str(v))

    if rtype == "math":
        math = etree.SubElement(region, f"{{{WS_NS}}}math")
        if data.get("result_ref"):
            math.set("resultRef", str(data["result_ref"]))

        math_str = data.get("math_string", "") or ""
        math_tag = data.get("math_tag", "")

        original_str: Optional[str] = None
        if original is not None:
            try:
                original_str = mathml_to_string(original)
            except Exception:
                original_str = None

        math_inner: Optional[etree._Element] = None
        if original is not None and math_str == original_str:
            math_inner = original
        elif math_str and not math_str.startswith("# ERROR"):
            try:
                math_inner = math_from_string(math_str, math_tag, original)
            except Exception as e:
                if original is None or not allow_fallback:
                    raise RepackError(f"cannot parse math string {math_str!r}: {e}") from e
                print(f"  Warning: region {data.get('region_id')}: cannot parse {math_str!r} ({e}); "
                      f"keeping the original math")
                math_inner = original
        elif original is not None:
            math_inner = original
        elif math_str:
            raise RepackError(f"math string {math_str!r} has no original XML to fall back to")

        if math_inner is not None:
            math.append(math_inner)

    elif rtype == "text":
        text = etree.SubElement(region, f"{{{WS_NS}}}text")
        if data.get("item_idref"):
            text.set("item-idref", data["item_idref"])
        if data.get("is_text_block"):
            text.set("is-text-block", data["is_text_block"])

        text_content = data.get("text", "") or ""
        fd: Optional[etree._Element] = None
        if original is not None and text_content == _get_text_from_xaml(original):
            fd = original
        elif text_content:
            fd = _make_xaml_flowdoc(text_content)
        else:
            fd = original
        orig_text = orig.find(f"{{{WS_NS}}}text") if orig is not None else None
        if orig_text is not None:
            # Keep the original's other children (nested inline-math regions)
            # in place; repack swaps in edited nested regions afterwards.
            for child in orig_text:
                if child.tag == f"{{{XAML_NS}}}FlowDocument":
                    if fd is not None:
                        text.append(fd)
                        fd = None
                else:
                    text.append(copy.deepcopy(child))
        if fd is not None:
            text.append(fd)

    elif rtype == "plot":
        if original is not None:
            region.append(original)

    return region, True


def _all_regions(root: etree._Element) -> List[etree._Element]:
    return root.findall(f".//{{{WS_NS}}}region")


def _plain_attrs(elem: etree._Element) -> Dict[str, str]:
    return {k: v for k, v in elem.attrib.items() if "}" not in k}


def cmd_unpack(args: argparse.Namespace) -> int:
    """Unpack a .mcdx file into an editable directory."""
    mcdx_path = args.input
    output_dir = args.output

    if not os.path.exists(mcdx_path):
        print(f"Error: File not found: {mcdx_path}")
        return 1

    os.makedirs(output_dir, exist_ok=True)
    assets_dir = os.path.join(output_dir, "assets")
    os.makedirs(assets_dir, exist_ok=True)

    print(f"Extracting {mcdx_path} ...")
    extract_mcdx(mcdx_path, assets_dir)

    worksheet_path = os.path.join(assets_dir, "mathcad", "worksheet.xml")
    if not os.path.exists(worksheet_path):
        print(f"Error: mathcad/worksheet.xml not found in {mcdx_path}")
        return 1

    with open(worksheet_path, "rb") as f:
        worksheet_xml = f.read()

    tree = parse_xml(worksheet_xml)
    regions = tree.findall(f".//{{{WS_NS}}}region")

    regions_data = []
    for region in regions:
        regions_data.append(_region_to_dict(region))

    # Also preserve worksheet-level attributes
    worksheet_attrs = dict(tree.attrib)
    for key in list(worksheet_attrs.keys()):
        if "}" in key:
            del worksheet_attrs[key]

    yaml_data = {
        "format_version": "1.0",
        "worksheet_attributes": worksheet_attrs,
        "regions": regions_data,
    }

    yaml_path = os.path.join(output_dir, "worksheet.yaml")
    with open(yaml_path, "w", encoding="utf-8") as f:
        yaml.dump(
            yaml_data,
            f,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
            width=120,
        )

    print(f"Created {yaml_path} with {len(regions_data)} regions")
    print(f"Assets extracted to {assets_dir}")
    return 0



def cmd_repack(args: argparse.Namespace) -> int:
    """Repack an editable directory into a .mcdx file."""
    input_dir = args.input
    output_mcdx = args.output
    allow_fallback = getattr(args, "allow_fallback", False)

    yaml_path = os.path.join(input_dir, "worksheet.yaml")
    assets_dir = os.path.join(input_dir, "assets")

    if not os.path.exists(yaml_path):
        print(f"Error: worksheet.yaml not found in {input_dir}")
        return 1
    if not os.path.exists(assets_dir):
        print(f"Error: assets directory not found in {input_dir}")
        return 1

    with open(yaml_path, "r", encoding="utf-8") as f:
        yaml_data = yaml.safe_load(f)

    regions_data = yaml_data.get("regions", []) or []
    worksheet_attrs = yaml_data.get("worksheet_attributes", {}) or {}

    # The unpacked worksheet.xml is the reference for everything not edited.
    base_path = os.path.join(assets_dir, "mathcad", "worksheet.xml")
    base_root: Optional[etree._Element] = None
    if os.path.exists(base_path):
        with open(base_path, "rb") as f:
            base_root = parse_xml(f.read())
    base_regions = {r.get("region-id"): r for r in _all_regions(base_root)} if base_root is not None else {}
    nested_ids = {rid for rid, r in base_regions.items() if _parent_region(r) is not None}

    built: List[Tuple[str, etree._Element, bool]] = []
    errors: List[str] = []
    n_changed = 0
    for data in regions_data:
        rid = data.get("region_id")
        orig = base_regions.get(str(rid)) if rid is not None else None
        try:
            region, changed = _dict_to_region(data, orig, allow_fallback)
        except RepackError as e:
            errors.append(f"region {rid}: {e}")
            continue
        n_changed += changed
        built.append((str(rid), region, changed))

    if errors:
        for err in errors:
            print(f"Error: {err}", file=sys.stderr)
        print("Nothing written. Fix the regions above, or pass --allow-fallback to keep their "
              "original math instead.", file=sys.stderr)
        return 1

    unchanged = (
        base_root is not None
        and n_changed == 0
        and [str(d.get("region_id")) for d in regions_data]
        == [r.get("region-id") for r in _all_regions(base_root)]
        and dict(worksheet_attrs) == _plain_attrs(base_root)
    )

    root: Optional[etree._Element] = None
    if not unchanged:
        # Prime binds both the default namespace and "ws" to the worksheet
        # namespace. lxml gives moved elements the first matching prefix, so
        # declare the default namespace first to keep Prime's unprefixed form.
        nsmap = dict(base_root.nsmap) if base_root is not None else dict(WORKSHEET_NSMAP)
        nsmap = {None: WS_NS, **{k: v for k, v in nsmap.items() if k is not None}}
        root = etree.Element(f"{{{WS_NS}}}worksheet", nsmap=nsmap)
        for k, v in worksheet_attrs.items():
            root.set(k, str(v))
        if base_root is not None:
            for k, v in base_root.attrib.items():
                if "}" in k:
                    root.set(k, v)
            for child in list(base_root):
                root.append(child)
        regions_el = root.find(f"{{{WS_NS}}}regions")
        if regions_el is None:
            regions_el = etree.SubElement(root, f"{{{WS_NS}}}regions")
        for child in list(regions_el):
            regions_el.remove(child)
        # Top-level regions go into <regions>. Nested ones (inline math in
        # text) are already inside their parent's copy; swap in edited ones.
        for rid, region, _changed in built:
            if rid not in nested_ids:
                regions_el.append(region)
        placed = {r.get("region-id"): r for r in _all_regions(root)}
        for rid, region, changed in built:
            if rid in nested_ids and changed:
                old = placed.get(rid)
                if old is None:
                    print(f"  Warning: region {rid} was nested in a region that no longer exists; dropped")
                else:
                    old.getparent().replace(old, region)
        kept = {rid for rid, _r, _c in built}
        for r in _all_regions(root):
            if r.get("region-id") in nested_ids and r.get("region-id") not in kept:
                r.getparent().remove(r)

    # Create temp directory for assembly
    with tempfile.TemporaryDirectory() as tmpdir:
        # Copy assets
        for item in os.listdir(assets_dir):
            src = os.path.join(assets_dir, item)
            dst = os.path.join(tmpdir, item)
            if os.path.isdir(src):
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)

        if root is not None:
            # Prime writes worksheet.xml without declaration or indentation.
            worksheet_path = os.path.join(tmpdir, "mathcad", "worksheet.xml")
            os.makedirs(os.path.dirname(worksheet_path), exist_ok=True)
            with open(worksheet_path, "wb") as f:
                f.write(to_xml_bytes(root, declaration=False, pretty=False))

        create_mcdx(tmpdir, output_mcdx)

    if unchanged:
        print("No edits found; worksheet.xml kept byte-for-byte")
    else:
        print(f"Rebuilt {n_changed} edited region(s), kept {len(built) - n_changed} unchanged")
    print(f"Created {output_mcdx}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="MCDX Converter")
    subparsers = parser.add_subparsers(dest="command", required=True)

    unpack_parser = subparsers.add_parser("unpack", help="Unpack .mcdx to editable directory")
    unpack_parser.add_argument("input", help="Input .mcdx file")
    unpack_parser.add_argument("output", help="Output directory")

    repack_parser = subparsers.add_parser("repack", help="Repack editable directory to .mcdx")
    repack_parser.add_argument("input", help="Input directory (containing worksheet.yaml and assets/)")
    repack_parser.add_argument("output", help="Output .mcdx file")
    repack_parser.add_argument(
        "--allow-fallback",
        action="store_true",
        help="If an edited math string cannot be parsed, keep the region's original math "
             "(with a warning) instead of failing",
    )

    args = parser.parse_args()
    if args.command == "unpack":
        sys.exit(cmd_unpack(args))
    elif args.command == "repack":
        sys.exit(cmd_repack(args))


if __name__ == "__main__":
    main()
