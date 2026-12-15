# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Converts Mathcad Prime `.mcdx` worksheets (ZIP/OPC package with XML math) into an editable `worksheet.yaml` and back. Plain Python 3.10+ scripts, dependencies `lxml` and `PyYAML` (`requirements.txt`); a `.venv/` exists in the repo root.

## Commands

```bash
source .venv/bin/activate && pip install -r requirements-dev.txt
pip install -e .                                           # installs the `mcdx` command
mcdx unpack 5.57.mcdx /tmp/out/      # -> /tmp/out/worksheet.yaml + /tmp/out/assets/
mcdx repack /tmp/out/ /tmp/out.mcdx  # --allow-fallback: keep original math on parse errors
mcdx show 5.57.mcdx                  # one line per region; also a git textconv (--script: as a script)
mcdx new out.mcdx --from sheet.txt   # new worksheet, empty or from a script (math lines, " text lines)
mcdx stats 5.57.mcdx                 # notation coverage (--json)
mcdx validate 5.57.mcdx              # against the XSDs inside the installed Prime's Ptc.Core.dll
python -m pytest                                          # single test: python -m pytest tests/test_notation.py -k region-16
```

No linter or build config. Tests use `5.57.mcdx` as the golden file (`tests/conftest.py` has `canonical()` = exclusive C14N for XML comparison). `tests/test_notation.py` round-trips every math region MathML → text → MathML; `KNOWN_GAPS` there are strict xfails, so when a notation fix makes one pass, remove its entry. `tests/test_prime.py` (marker `prime`, opt-in via `MCDX_PRIME=1`) runs files through the user's real Prime 12 under Wine via `prime_check.check_in_prime` (C# harness in `prime_harness/`, automation API: Open → Synchronize → SaveAs → Close; attaches to the running Prime and takes about 1–3 s). `Synchronize()` only starts the recalculation (calling it again restarts it), so the harness re-saves until `result.xml` has no `Pending` results (`MCDX_CALC_TIMEOUT_MS`, default 60000) and reports `pending`/`waitedMs`; Prime keeps the saved file open, so read it with shared access. A matrix inverse crashes Prime 12 under Wine (.NET internal error 0xc0000025, independent of our XML): keep `M^{-1}` out of Prime checks; after a crash (`RPC call failed`, then `REGDB_E_CLASSNOTREG`) restart Prime with `mathcad-prime < /dev/null` (background). Prime rewrites all parts and layout on save, so compare `math_by_region` of Prime's re-save of the original against Prime's re-save of ours. Notation changes can also be checked directly:

```bash
python3 -c "from math_notation import string_to_mathml, mathml_to_string as m; print(m(string_to_mathml('f(x) := sqrt(x)')))"
```

## Architecture

Three modules, flat layout:

- `mcdx_utils.py` — Mathcad/OPC namespace map (`NS`, `WORKSHEET_NSMAP`, `MATH_NS`, `WS_NS`, `XAML_NS`), XML parse/serialize, ZIP extract/create.
- `mcdx_regions.py` — region-level XML logic: `region_to_dict` (region → YAML dict), `dict_to_region` (dict → region, verbatim where unedited), `math_from_string`, `RepackError`, `worksheet_root` (namespace-safe root builder).
- `mcdx_worksheet.py` — `Worksheet`: in-memory read/edit API (`new`, `open`, `regions`, `set_math`, `set_text`, `add_math`, `add_text(text, after, like)`, `delete`, `save`). New text regions have no `item-idref`/XAML package: Prime 12 accepts the filled placeholder and creates the package on save. Holds ZIP entries in original order; unedited save returns the original bytes; per-region first-seen math kept in `_originals` for label transfer.
- `mcdx_blank.py` — `blank_package()`: an empty worksheet written from scratch (Prime's automation API can't create one); claims Prime 11 so Prime 11 and 12 open it. `Worksheet.new(path)` uses it.
- `mcdx_layout.py` — size estimates for new regions (`math_size`, `text_width`/`text_size`), fitted to the sizes Prime stored in real worksheets. `_new_region` stacks new regions on Prime's 5 mm grid (`GRID`) below the anchor's `top + actualHeight`; Prime keeps `top`/`left` and replaces the sizes on save, so an underestimate means overlap. `=` results take the height of the tallest defined value they reference (`value_heights`); `solve ->` with an open result reserves 3 rows; new text gets a `width` (Prime wraps width-less text at 200).
- `mcdx_script.py` — scripts (one region per line, `"` text, `#` comments): `parse_script`, `worksheet_from_script` (all bad lines in one `RepackError`), `worksheet_to_script`. Used by `mcdx new --from`, `mcdx show --script` and the MCP `new_worksheet`.
- `mcdx_xaml.py` — text of text regions (`flowdocument_text`: one line per block, shared by package and placeholder reading; new text is written as one `Paragraph` per line). Prime keeps it in `mathcad/xaml/*.XamlPackage` (linked via `item-idref` → `worksheet.xml.rels`); the worksheet `FlowDocument` is an empty placeholder. Prime 12 uses the placeholder if it has content, so edits go there; reads need the package (`text_lookup`).
- `mcdx_schema.py` — schema validation. Reads the XSDs embedded as .NET manifest resources in the installed Prime's `Ptc.Core.dll` (found via `MCDX_PTC_CORE`, Wine prefixes, `%ProgramFiles%`), identifies them by `targetNamespace` (later duplicates win), rewrites `xs:import` locations and caches them in `~/.cache/mcdx/schemas/<dll-sha>-v<N>/`. Never commit PTC's schemas. `validate_package(path|bytes)` → `[SchemaIssue(part, line, message)]`; `SchemaUnavailable` when there's no install. Tests needing the DLL skip without it.
- `mcdx_cli.py` — the `mcdx` command (`unpack`, `repack` (warns on schema problems), `show`, `stats`, `validate`); `mcdx_converter.main` delegates to it.
- `mcdx_mcp.py` — MCP server (`mcdx-mcp`, MCP Python SDK v2: `MCPServer`, `ToolError`; tools return `TypedDict`s so clients get structured output). Sessions: module-level `SESSIONS` dict keyed by absolute path. `new_worksheet` puts a `Worksheet.new` (optionally from a script) into `SESSIONS` without touching disk; `save_worksheet` writes it. Tests drive it in-process with `mcp.Client(mcdx_mcp.server)` (anyio). `verify_in_prime` is registered only if `prime_check` imports (it is in `py-modules`, like every module: a module missing there breaks the installed `mcdx-mcp` outside the repo, which `test_stdio_server_answers` catches); it compares math regions by document position because Prime renumbers region ids on save, labels each difference `math` or `attributes`, ignores labels Prime marks `label-is-contextual="true"` (after calculating, Prime labels every reference to a defined name `VARIABLE` and π `CONSTANT`), and returns `results` (values/errors from Prime's re-save via `mcdx_results`). `save_worksheet` to another path moves the session to that path ("Save As"; `Worksheet.save` sets `ws.path`).
- `mcdx_results.py` — `results_by_region(path|bytes)`: region-id → `RegionResult(status, value, error)` from `mathcad/result.xml` (`resultData` linked by `<math resultRef>`; value is `ml:result` in the text notation, error is the `engineError` `resource-string`).
- `mcdx_converter.py` — `unpack`/`repack` (YAML ↔ package), thin layer over `Worksheet`. Unpack extracts the ZIP into `assets/`, keeps the source as `.original.mcdx` and writes `ws.regions(include_xml=True)` (types: `math`, `text`, `plot`, `unknown`). Repack: `package_from_dir` = `.original.mcdx` with changed/added/deleted `assets/` files applied (order and compression kept; unchanged → original bytes; no original copy → sorted zip, for old directories), then `Worksheet.from_bytes` → `apply_regions(yaml regions, worksheet_attributes)` (which uses `dict_to_region`) → `save(overwrite=True)`.
- `math_notation.py` — bidirectional Mathcad MathML (`ml:` namespace) ↔ text notation, built around a dataclass AST (`Define`, `SymEval`, `Apply`, `Command`, `Eval`, …):
  - MathML → AST: `mathml_to_ast`; AST → string: `_ast_to_string` (driven by `PRECEDENCE` / `INFIX_OPS` and `_paren_if_needed`).
  - string → AST: regex `tokenize` + recursive-descent `Parser` (`parse_assign` → `parse_arrow` → `parse_pipe` → `parse_equal` → add/mul/power/unary/postfix/primary); AST → MathML: `_ast_to_mathml`.
  - Public entry points: `mathml_to_string`, `string_to_mathml`.

**Repack fidelity:** repack uses the unpacked `assets/mathcad/worksheet.xml` as the reference (the YAML wins over hand edits there). A region whose YAML matches `region_to_dict(original)` (ignoring `original_xml`) is copied verbatim; in an edited region, parts that weren't edited (math string, text) are still taken from the original. If nothing changed, worksheet.xml is not rewritten at all (byte-identical). Edited math goes through `math_from_string`, which also copies `ml:id` attributes (`labels`, …) from the original via `transfer_id_attributes`, matching ids by name (`id_name`) and occurrence, and each integral's `algorithm` (present or not) via `transfer_integral_algorithms`. An unparseable edited string is a `RepackError` (exit 1, nothing written) unless `--allow-fallback`. The YAML `original_xml` (base64) is only the fallback when there is no matching region in assets. Unsupported constructs (programming blocks, units, plots) survive untouched as long as they aren't edited.

**Nested regions:** inline math inside text lives at `region/text/regions/region`. Unpack lists every region flat (`.//region`, document order) and marks nested ones with `parent_region_id` (informational). Repack puts only top-level regions into `<regions>`; nested ones stay inside their parent's copy and edited ones are swapped in by region-id.

**Namespaces:** Prime binds both the default namespace and `ws` to the worksheet namespace. lxml gives moved/appended elements the first matching declaration, so the output root is built with the default namespace declared first (otherwise every region becomes `ws:region`). Math elements are created with `nsmap={"ml": MATH_NS}` (`_make_math`) so they never get `ns0:`.

**Adding an operator/construct** touches all four directions in `math_notation.py`: `mathml_to_ast`, `_ast_to_string` (plus `PRECEDENCE`/`INFIX_OPS` for infix ops), the tokenizer/`Parser`, and `_ast_to_mathml`. The string form must parse back to the same MathML, or round-trips silently fall back to `original_xml`. Update the notation table in `README.md` too. Conventions: `{...}` is grouping that precedence needs but Prime only implies (fraction parts, exponents, a right operand of equal precedence such as `a + {b + c}`: everything parses left to right, `=` chains too), `(...)` is an explicit `ml:parens`; calls with several arguments are `apply(id, sequence(args))`; a command keyword with several arguments nests left (`((solve a) b)`), a lone keyword is bare; `t.max` is an id with a XAML `Span`/`pw:Subscript` (literal subscript); `expr ->` has a placeholder result; `a -> r =` is eval(symEval); `KEYWORD_FUNCTIONS` (root, if, clear, …) get `labels="KEYWORD"` or Prime can't resolve them; symbolic integrals have no `algorithm`; `-1` directly before a number is a literal `ml:real -1` (Prime stores typed numbers that way), `neg(1)` is negation of a literal; `2π` is `ml:scale`; a trailing `=` is `ml:eval` (inside `:=` too).
