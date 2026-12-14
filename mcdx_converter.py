#!/usr/bin/env python3
"""MCDX Converter - unpack and repack Mathcad Prime .mcdx files for editing."""

import argparse
import io
import os
import shutil
import sys
import time
import zipfile
from typing import Dict

import yaml

from mcdx_utils import extract_mcdx
from mcdx_worksheet import Worksheet
from mcdx_xaml import text_lookup
from mcdx_regions import (  # noqa: F401  (math_from_string, RepackError re-exported)
    RepackError,
    math_from_string,
)


ORIGINAL_COPY = ".original.mcdx"  # unpack keeps the source here; repack builds on it


def assets_text_lookup(assets_dir: str):
    """Text lookup (item-idref -> text) over an unpacked assets directory."""
    def read_part(name: str):
        path = os.path.join(assets_dir, *name.split("/"))
        if not os.path.isfile(path):
            return None
        with open(path, "rb") as f:
            return f.read()
    return text_lookup(read_part)


def _asset_files(assets_dir: str) -> Dict[str, bytes]:
    files = {}
    for root, _dirs, names in os.walk(assets_dir):
        for name in names:
            path = os.path.join(root, name)
            with open(path, "rb") as f:
                files[os.path.relpath(path, assets_dir).replace(os.sep, "/")] = f.read()
    return files


def package_from_dir(input_dir: str) -> bytes:
    """The package an unpacked directory stands for: the original file (kept by
    unpack) with the files of ``assets/`` swapped in where they differ, removed
    where deleted and appended where new. Entry order and compression come from
    the original; if nothing differs, the original bytes are returned as they are.
    Directories from older versions (no original copy) are zipped in sorted order."""
    assets = _asset_files(os.path.join(input_dir, "assets"))
    original_path = os.path.join(input_dir, ORIGINAL_COPY)
    buf = io.BytesIO()
    if not os.path.isfile(original_path):
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for name in sorted(assets):
                z.writestr(name, assets[name])
        return buf.getvalue()
    with open(original_path, "rb") as f:
        original = f.read()
    with zipfile.ZipFile(io.BytesIO(original)) as src:
        infos = [i for i in src.infolist() if not i.is_dir()]
        if {i.filename for i in infos} == set(assets) and all(src.read(i) == assets[i.filename] for i in infos):
            return original
        with zipfile.ZipFile(buf, "w") as dst:
            for info in infos:
                if info.filename in assets:
                    dst.writestr(info, assets.pop(info.filename))
            for name in sorted(assets):  # new files go last
                dst.writestr(zipfile.ZipInfo(name, date_time=time.localtime()[:6]), assets[name],
                             compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def cmd_unpack(args: argparse.Namespace) -> int:
    """Unpack a .mcdx file into an editable directory."""
    mcdx_path = args.input
    output_dir = args.output

    if not os.path.exists(mcdx_path):
        print(f"Error: File not found: {mcdx_path}")
        return 1
    try:
        ws = Worksheet.open(mcdx_path)
    except ValueError as e:
        print(f"Error: {e}")
        return 1

    os.makedirs(output_dir, exist_ok=True)
    assets_dir = os.path.join(output_dir, "assets")
    print(f"Extracting {mcdx_path} ...")
    extract_mcdx(mcdx_path, assets_dir)
    shutil.copyfile(mcdx_path, os.path.join(output_dir, ORIGINAL_COPY))

    regions_data = ws.regions(include_xml=True)
    yaml_data = {
        "format_version": "1.0",
        "worksheet_attributes": ws.worksheet_attributes(),
        "regions": regions_data,
    }
    yaml_path = os.path.join(output_dir, "worksheet.yaml")
    with open(yaml_path, "w", encoding="utf-8") as f:
        yaml.dump(yaml_data, f, allow_unicode=True, sort_keys=False, default_flow_style=False, width=120)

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
        yaml_data = yaml.safe_load(f) or {}

    try:
        ws = Worksheet.from_bytes(package_from_dir(input_dir), output_mcdx)
    except ValueError as e:
        print(f"Error: {e}")
        return 1
    regions_data = yaml_data.get("regions", []) or []
    try:
        n_changed = ws.apply_regions(regions_data, yaml_data.get("worksheet_attributes", {}) or {},
                                     allow_fallback)
    except RepackError as e:
        for line in str(e).splitlines():
            print(f"Error: {line}", file=sys.stderr)
        print("Nothing written. Fix the regions above, or pass --allow-fallback to keep their "
              "original math instead.", file=sys.stderr)
        return 1
    ws.save(output_mcdx, overwrite=True)

    if n_changed == 0 and not ws.dirty:
        print("No edits found; worksheet.xml kept byte-for-byte")
    else:
        print(f"Rebuilt {n_changed} edited region(s), kept {len(regions_data) - n_changed} unchanged")
    print(f"Created {output_mcdx}")
    return 0


def main():
    """``python3 mcdx_converter.py ...`` is kept as an alias of the ``mcdx`` CLI."""
    from mcdx_cli import main as cli_main
    sys.exit(cli_main())


if __name__ == "__main__":
    main()
