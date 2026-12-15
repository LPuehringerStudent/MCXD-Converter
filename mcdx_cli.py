"""The ``mcdx`` command line.

    mcdx unpack  sheet.mcdx dir/          worksheet.yaml + assets/ for editing
    mcdx repack  dir/ sheet.mcdx          and back (--allow-fallback, see README)
    mcdx new     sheet.mcdx [--from F]    new worksheet, empty or from a script
    mcdx show    sheet.mcdx [--script]    one line per region, readable
    mcdx stats   PATH... [--json]         notation coverage over worksheets
    mcdx validate PATH...                 check against Prime's own XML schemas
"""

import argparse
import collections
import copy
import json
import os
import sys
import zipfile
from typing import Any, Dict, List, Optional

from lxml import etree

from mcdx_converter import cmd_repack, cmd_unpack
from mcdx_regions import RepackError, math_from_string
from mcdx_schema import SchemaUnavailable, validate_package
from mcdx_script import worksheet_from_script, worksheet_to_script
from mcdx_utils import WS_NS
from mcdx_worksheet import Worksheet
from math_notation import mathml_to_string


def _one_line(s: str) -> str:
    return s.strip().replace("\n", " \\n ")


def format_region(region: Dict[str, Any]) -> str:
    """``[id] type: content``; nested (inline) regions are indented."""
    rtype = region["type"]
    if rtype == "math":
        content = region.get("math_string", "")
    elif rtype == "text":
        content = region.get("text", "")
    elif rtype == "plot":
        content = (region.get("description") or "").splitlines()[0] if region.get("description") else ""
    else:
        content = ""
    indent = "  " if region.get("parent_region_id") else ""
    return f"{indent}[{region['region_id']}] {rtype}: {_one_line(content)}".rstrip()


def cmd_show(args: argparse.Namespace) -> int:
    ws = Worksheet.open(args.file)
    if args.script:
        sys.stdout.write(worksheet_to_script(ws))
        return 0
    for region in ws.regions():
        print(format_region(region))
    return 0


def cmd_new(args: argparse.Namespace) -> int:
    """Create a worksheet, empty or from a script (see mcdx_script)."""
    if os.path.exists(args.output) and not args.force:
        print(f"Error: {args.output} already exists (use --force to replace it)", file=sys.stderr)
        return 1
    if args.script is None:
        ws = Worksheet.new(args.output)
    else:
        if args.script == "-":
            script = sys.stdin.read()
        else:
            with open(args.script, encoding="utf-8-sig") as f:
                script = f.read()
        try:
            ws = worksheet_from_script(script, args.output)
        except RepackError as e:
            print(f"Error: {args.script}: nothing written:\n{e}", file=sys.stderr)
            return 1
    ws.save(overwrite=args.force)
    n = len(ws.regions())
    print(f"Created {args.output} ({n} region{'s' if n != 1 else ''})")
    _warn_schema(args.output)
    return 0


def _canonical(elem: etree._Element) -> bytes:
    return etree.tostring(copy.deepcopy(elem), method="c14n", exclusive=True)


def _find_mcdx(paths: List[str]) -> List[str]:
    found = []
    for path in paths:
        if os.path.isdir(path):
            for root, _dirs, files in os.walk(path):
                found += [os.path.join(root, f) for f in sorted(files) if f.lower().endswith(".mcdx")]
        else:
            found.append(path)
    return found


def coverage(paths: List[str]) -> Dict[str, Any]:
    """Notation coverage: which math regions survive MathML -> text -> MathML.

    A region round-trips when the rebuilt MathML (with identifier labels
    carried over, as repack does) is exactly the original XML. For the
    others, ``unsupported_tags`` counts the MathML tags whose number differs
    between original and rebuilt, which points at the construct to implement.
    """
    report: Dict[str, Any] = {"files": 0, "math_regions": 0, "roundtrip": 0, "failures": [],
                              "unsupported_tags": {}, "errors": []}
    tags: collections.Counter = collections.Counter()
    for path in _find_mcdx(paths):
        try:
            with zipfile.ZipFile(path) as z:
                root = etree.fromstring(z.read("mathcad/worksheet.xml"))
        except (OSError, KeyError, zipfile.BadZipFile, etree.XMLSyntaxError) as e:
            report["errors"].append({"file": path, "error": str(e)})
            continue
        report["files"] += 1
        for region in root.iter(f"{{{WS_NS}}}region"):
            math = region.find(f"{{{WS_NS}}}math")
            if math is None or not len(math):
                continue
            report["math_regions"] += 1
            original = math[0]
            text = ""
            try:
                text = mathml_to_string(original)
                rebuilt = math_from_string(text, etree.QName(original).localname, original)
            except Exception as e:  # noqa: BLE001 - any failure is a coverage gap
                reason, rebuilt = f"{type(e).__name__}: {e}", None
            else:
                if _canonical(rebuilt) == _canonical(original):
                    report["roundtrip"] += 1
                    continue
                reason = "rebuilt MathML differs"
            orig_tags = collections.Counter(etree.QName(e).localname for e in original.iter())
            new_tags = collections.Counter(
                etree.QName(e).localname for e in rebuilt.iter()) if rebuilt is not None else collections.Counter()
            diff = sorted(t for t in orig_tags if orig_tags[t] != new_tags.get(t, 0))
            tags.update(diff)
            if diff:
                reason += f" (tags: {', '.join(diff)})"
            report["failures"].append({"file": path, "region_id": region.get("region-id"),
                                       "math_string": text, "reason": reason})
    report["unsupported_tags"] = dict(tags.most_common())
    return report


def cmd_stats(args: argparse.Namespace) -> int:
    report = coverage(args.paths)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    total, ok = report["math_regions"], report["roundtrip"]
    pct = f" ({100 * ok / total:.0f}%)" if total else ""
    print(f"{report['files']} file(s), {ok}/{total} math regions round-trip{pct}")
    if report["unsupported_tags"]:
        print("Tags involved in failures:")
        for tag, n in report["unsupported_tags"].items():
            print(f"  {tag:20} {n}")
    if report["failures"]:
        print("Failing regions:")
        for f in report["failures"]:
            print(f"  {f['file']} [{f['region_id']}] {f['math_string']}  -- {f['reason']}")
    for err in report["errors"]:
        print(f"  could not read {err['file']}: {err['error']}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    """Exit 0 if every file matches Prime's schemas, 1 if not, 2 if the schemas
    can't be loaded (no Prime install found)."""
    invalid = False
    for path in _find_mcdx(args.paths):
        try:
            issues = validate_package(path)
        except SchemaUnavailable as e:
            print(f"Error: can't load Prime's schemas: {e}", file=sys.stderr)
            return 2
        except (OSError, KeyError, zipfile.BadZipFile) as e:
            print(f"{path}: could not read: {e}")
            invalid = True
            continue
        if not issues:
            print(f"{path}: valid")
        invalid = invalid or bool(issues)
        for issue in issues:
            print(f"{path}: {issue}")
    return 1 if invalid else 0


def cmd_repack_checked(args: argparse.Namespace) -> int:
    """repack, then warn if the output doesn't match Prime's schemas (only when
    a Prime install is there to provide them)."""
    status = cmd_repack(args)
    if status == 0:
        _warn_schema(args.output)
    return status


def _warn_schema(path: str) -> None:
    """Warn on stderr if ``path`` doesn't match Prime's schemas (only when a
    Prime install is there to provide them)."""
    try:
        issues = validate_package(path)
    except SchemaUnavailable:
        return
    if issues:
        print(f"Warning: {path} does not match Prime's schema; Prime may refuse it:", file=sys.stderr)
        for issue in issues:
            print(f"  {issue}", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mcdx", description="Read and edit Mathcad Prime .mcdx worksheets as text")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("unpack", help="unpack .mcdx into worksheet.yaml + assets/")
    p.add_argument("input", help="input .mcdx file")
    p.add_argument("output", help="output directory")
    p.set_defaults(func=cmd_unpack)

    p = sub.add_parser("repack", help="repack an unpacked directory into .mcdx")
    p.add_argument("input", help="directory containing worksheet.yaml and assets/")
    p.add_argument("output", help="output .mcdx file")
    p.add_argument("--allow-fallback", action="store_true",
                   help="if an edited math string cannot be parsed, keep the region's original math "
                        "(with a warning) instead of failing")
    p.set_defaults(func=cmd_repack_checked)

    p = sub.add_parser("new", help="create a worksheet, empty or from a script of math and text lines")
    p.add_argument("output", help="the .mcdx file to create")
    p.add_argument("--from", dest="script", metavar="SCRIPT",
                   help='script file ("-" for stdin): one math region per line, lines starting with " are text')
    p.add_argument("--force", action="store_true", help="replace the output file if it exists")
    p.set_defaults(func=cmd_new)

    p = sub.add_parser("show", help="print a worksheet as text, one line per region")
    p.add_argument("file", help=".mcdx file")
    p.add_argument("--script", action="store_true",
                   help="print math and text as a script that mcdx new --from reads")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("stats", help="notation coverage report over .mcdx files or directories")
    p.add_argument("paths", nargs="+", help=".mcdx files or directories (searched recursively)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("validate", help="check .mcdx files against the XML schemas of the installed Mathcad Prime")
    p.add_argument("paths", nargs="+", help=".mcdx files or directories (searched recursively)")
    p.set_defaults(func=cmd_validate)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (OSError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def main_entry() -> None:
    """Console-script entry point."""
    sys.exit(main())


if __name__ == "__main__":
    main_entry()
