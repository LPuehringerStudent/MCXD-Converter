#!/usr/bin/env python3
"""MCDX Converter - unpack and repack Mathcad Prime .mcdx files for editing."""

import argparse
import os
import shutil
import sys
import tempfile
from typing import List, Optional, Tuple

import yaml
from lxml import etree

from mcdx_utils import WS_NS, create_mcdx, extract_mcdx, parse_xml, to_xml_bytes
from mcdx_xaml import text_lookup
from mcdx_regions import (  # noqa: F401  (math_from_string, RepackError re-exported)
    RepackError,
    all_regions,
    dict_to_region,
    math_from_string,
    parent_region,
    plain_attrs,
    region_to_dict,
    worksheet_root,
)


def assets_text_lookup(assets_dir: str):
    """Text lookup (item-idref -> text) over an unpacked assets directory."""
    def read_part(name: str):
        path = os.path.join(assets_dir, *name.split("/"))
        if not os.path.isfile(path):
            return None
        with open(path, "rb") as f:
            return f.read()
    return text_lookup(read_part)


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
    lookup = assets_text_lookup(assets_dir)

    regions_data = []
    for region in regions:
        regions_data.append(region_to_dict(region, lookup))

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
    base_regions = {r.get("region-id"): r for r in all_regions(base_root)} if base_root is not None else {}
    lookup = assets_text_lookup(assets_dir)
    nested_ids = {rid for rid, r in base_regions.items() if parent_region(r) is not None}

    built: List[Tuple[str, etree._Element, bool]] = []
    errors: List[str] = []
    n_changed = 0
    for data in regions_data:
        rid = data.get("region_id")
        orig = base_regions.get(str(rid)) if rid is not None else None
        try:
            region, changed = dict_to_region(data, orig, allow_fallback, lookup)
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
        == [r.get("region-id") for r in all_regions(base_root)]
        and dict(worksheet_attrs) == plain_attrs(base_root)
    )

    root: Optional[etree._Element] = None
    if not unchanged:
        root = worksheet_root(base_root, worksheet_attrs)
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
        placed = {r.get("region-id"): r for r in all_regions(root)}
        for rid, region, changed in built:
            if rid in nested_ids and changed:
                old = placed.get(rid)
                if old is None:
                    print(f"  Warning: region {rid} was nested in a region that no longer exists; dropped")
                else:
                    old.getparent().replace(old, region)
        kept = {rid for rid, _r, _c in built}
        for r in all_regions(root):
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
