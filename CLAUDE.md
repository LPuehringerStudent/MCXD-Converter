# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Converts Mathcad Prime `.mcdx` worksheets (ZIP/OPC package with XML math) into an editable `worksheet.yaml` and back. Plain Python 3.10+ scripts, dependencies `lxml` and `PyYAML` (`requirements.txt`); a `.venv/` exists in the repo root.

## Commands

```bash
source .venv/bin/activate && pip install -r requirements.txt
python3 mcdx_converter.py unpack 5.57.mcdx /tmp/out/      # -> /tmp/out/worksheet.yaml + /tmp/out/assets/
python3 mcdx_converter.py repack /tmp/out/ /tmp/out.mcdx
```

There is no test suite, linter or build config. `5.57.mcdx` is a real sample worksheet: use an unpack → repack → unpack round trip on it to check changes (compare the two `worksheet.yaml` files; parse failures print `Warning: Failed to parse math string`). Notation changes can be checked directly:

```bash
python3 -c "from math_notation import string_to_mathml, mathml_to_string as m; print(m(string_to_mathml('f(x) := sqrt(x)')))"
```

## Architecture

Three modules, flat layout:

- `mcdx_utils.py` — Mathcad/OPC namespace map (`NS`, `WORKSHEET_NSMAP`, `MATH_NS`, `WS_NS`, `XAML_NS`), XML parse/serialize, ZIP extract/create.
- `mcdx_converter.py` — CLI (`unpack`/`repack`). Unpack extracts the whole ZIP into `assets/`, then reads only `mathcad/worksheet.xml` and turns each `<region>` into a YAML dict via `_region_to_dict` (types: `math`, `text`, `plot`, `unknown`). Repack rebuilds `worksheet.xml` from YAML via `_dict_to_region`, copies `assets/` verbatim and overwrites `mathcad/worksheet.xml` in the copy. Everything else in the package (results, settings, XAML FlowDocuments, rels) passes through untouched.
- `math_notation.py` — bidirectional Mathcad MathML (`ml:` namespace) ↔ text notation, built around a dataclass AST (`Define`, `SymEval`, `Apply`, `Command`, `Eval`, …):
  - MathML → AST: `mathml_to_ast`; AST → string: `_ast_to_string` (driven by `PRECEDENCE` / `INFIX_OPS` and `_paren_if_needed`).
  - string → AST: regex `tokenize` + recursive-descent `Parser` (`parse_assign` → `parse_arrow` → `parse_pipe` → `parse_equal` → add/mul/power/unary/postfix/primary); AST → MathML: `_ast_to_mathml`.
  - Public entry points: `mathml_to_string`, `string_to_mathml`.

**Fallback design:** every math/text/plot region also stores its original XML (base64, `original_xml`) in the YAML. On repack, the edited `math_string` is re-parsed; if that fails, the original XML is used and a warning is printed. Unsupported constructs (programming blocks, units, plots) therefore survive round-trips without being editable — keep this fallback intact when changing either direction.

**Adding an operator/construct** touches all four directions in `math_notation.py`: `mathml_to_ast`, `_ast_to_string` (plus `PRECEDENCE`/`INFIX_OPS` for infix ops), the tokenizer/`Parser`, and `_ast_to_mathml`. The string form must parse back to the same MathML, or round-trips silently fall back to `original_xml`. Update the notation table in `README.md` too.
