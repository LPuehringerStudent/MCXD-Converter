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
from typing import Any, Dict, List, Optional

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
from math_notation import mathml_to_string, string_to_mathml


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
                to_xml_bytes(math_inner, declaration=False)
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
                to_xml_bytes(fd, declaration=False)
            ).decode("ascii")
        else:
            result["text"] = ""
            result["original_xml"] = ""

    elif plot is not None:
        result["type"] = "plot"
        result["description"] = _describe_plot(plot)
        result["original_xml"] = base64.b64encode(
            to_xml_bytes(plot, declaration=False)
        ).decode("ascii")

    else:
        # Unknown region type - preserve as-is
        result["original_xml"] = base64.b64encode(
            to_xml_bytes(region, declaration=False)
        ).decode("ascii")

    return result


def _describe_plot(plot: etree._Element) -> str:
    """Generate a human-readable description of a plot region."""
    lines = []
    tag = plot.tag.split("}")[-1] if "}" in plot.tag else plot.tag
    lines.append(f"Plot type: {tag}")
    for child in plot:
        ctag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
        lines.append(f"  {ctag}: {dict(child.attrib)}")
    return "\n".join(lines)


def _dict_to_region(data: Dict[str, Any]) -> etree._Element:
    """Convert a region dictionary back to an XML element."""
    region = etree.Element(f"{{{WS_NS}}}region", nsmap=WORKSHEET_NSMAP)

    # Restore attributes
    attrs = dict(data.get("attributes", {}))
    if "region_id" in data:
        attrs["region-id"] = str(data["region_id"])
    for k, v in attrs.items():
        region.set(k, v)

    rtype = data.get("type", "unknown")

    if rtype == "math":
        math = etree.SubElement(region, f"{{{WS_NS}}}math")
        if data.get("result_ref"):
            math.set("resultRef", str(data["result_ref"]))

        math_str = data.get("math_string", "")
        original_xml_b64 = data.get("original_xml", "")
        math_tag = data.get("math_tag", "")

        math_inner: Optional[etree._Element] = None
        if math_str and not math_str.startswith("# ERROR"):
            try:
                math_inner = string_to_mathml(math_str)
            except Exception as e:
                print(f"  Warning: Failed to parse math string: {math_str}")
                print(f"    Error: {e}")

        if math_inner is None and original_xml_b64:
            try:
                math_inner = parse_xml(base64.b64decode(original_xml_b64))
            except Exception as e:
                print(f"  Warning: Failed to restore original math XML: {e}")

        if math_inner is not None:
            # Wrap eval regions that contain simple expressions
            if math_tag == "eval" and math_inner.tag != f"{{{MATH_NS}}}eval":
                eval_el = etree.Element(f"{{{MATH_NS}}}eval")
                eval_el.append(math_inner)
                uo = etree.SubElement(eval_el, f"{{{MATH_NS}}}unitOverride")
                uo.append(etree.Element(f"{{{MATH_NS}}}placeholder"))
                math_inner = eval_el
            math.append(math_inner)

    elif rtype == "text":
        text = etree.SubElement(region, f"{{{WS_NS}}}text")
        if data.get("item_idref"):
            text.set("item-idref", data["item_idref"])
        if data.get("is_text_block"):
            text.set("is-text-block", data["is_text_block"])

        text_content = data.get("text", "")
        original_xml_b64 = data.get("original_xml", "")

        fd: Optional[etree._Element] = None
        if text_content:
            # Reconstruct FlowDocument from text
            fd = _make_xaml_flowdoc(text_content)
        elif original_xml_b64:
            try:
                fd = parse_xml(base64.b64decode(original_xml_b64))
            except Exception as e:
                print(f"  Warning: Failed to restore original text XML: {e}")

        if fd is not None:
            text.append(fd)

    elif rtype == "plot":
        original_xml_b64 = data.get("original_xml", "")
        if original_xml_b64:
            try:
                plot = parse_xml(base64.b64decode(original_xml_b64))
                region.append(plot)
            except Exception as e:
                print(f"  Warning: Failed to restore original plot XML: {e}")

    else:
        original_xml_b64 = data.get("original_xml", "")
        if original_xml_b64:
            try:
                orig = parse_xml(base64.b64decode(original_xml_b64))
                region.append(orig)
            except Exception as e:
                print(f"  Warning: Failed to restore original region XML: {e}")

    return region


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

    regions_data = yaml_data.get("regions", [])
    worksheet_attrs = yaml_data.get("worksheet_attributes", {})

    # Build new worksheet.xml
    root = etree.Element(f"{{{WS_NS}}}worksheet", nsmap=WORKSHEET_NSMAP)
    for k, v in worksheet_attrs.items():
        root.set(k, v)

    regions_el = etree.SubElement(root, f"{{{WS_NS}}}regions")
    for region_data in regions_data:
        region = _dict_to_region(region_data)
        regions_el.append(region)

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

        # Overwrite worksheet.xml
        worksheet_path = os.path.join(tmpdir, "mathcad", "worksheet.xml")
        os.makedirs(os.path.dirname(worksheet_path), exist_ok=True)
        with open(worksheet_path, "wb") as f:
            f.write(to_xml_bytes(root))

        # Create the .mcdx file
        create_mcdx(tmpdir, output_mcdx)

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

    args = parser.parse_args()
    if args.command == "unpack":
        sys.exit(cmd_unpack(args))
    elif args.command == "repack":
        sys.exit(cmd_repack(args))


if __name__ == "__main__":
    main()
