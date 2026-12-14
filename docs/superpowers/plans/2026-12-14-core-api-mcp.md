# Core API, CLI, MCP Server and Prime Check: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a `Worksheet` core with an everyday `mcdx` CLI and an MCP server on top, plus a Prime-under-Wine check and fixes for the 4 known notation gaps. Each lands on its own branch.

**Architecture:** Flat modules at the repo root:
- Region XML logic moves from `mcdx_converter.py` into `mcdx_regions.py`.
- `mcdx_worksheet.Worksheet` edits the worksheet XML tree in place and writes the ZIP back in its original entry order.
- `mcdx_cli.py` (CLI) and `mcdx_mcp.py` (FastMCP) are thin layers over it.
- `prime_check.py` drives a C# console app (`prime_harness/`) that uses `Ptc.MathcadPrime.Automation` under Wine.

**Tech Stack:** Python 3.10+, lxml, PyYAML, pytest, `mcp` (FastMCP, optional extra), .NET 8 (C#, `net8.0-windows`) under Wine.

**Spec:** `docs/superpowers/specs/2026-12-14-core-api-mcp-design.md`

## Global Constraints

- Worktree `/home/laurenz/Documents/gitRepos/MCXD-Converter-auto`. Branches are cut from `auto/spec`. `feat/mcp-server` is cut from `feat/core-api`. Never push, and never touch `main`.
- Modules stay flat. No file moves that the independent branches would conflict on. `feat/notation-gaps` touches only `math_notation.py`, `tests/test_notation.py`, and the notation table in `README.md`.
- The core does not import `mcp`. `mcp` is the optional extra `[mcp]`.
- Unedited content is written back verbatim. An unedited open + save is byte-identical per ZIP entry.
- Unparseable math raises `RepackError`. There is no silent fallback.
- Prime uses `/opt/wine-cachyos/bin/wine` with `WINEPREFIX=~/.local/share/wineprefixes/mathcad`, and only ever opens temporary copies. Never change Prime settings or the license configuration, never reinstall, and never delete prefix data.
- The Prime check is best-effort, with about 2 hours including Wine fixing. It never blocks another branch.
- The existing golden tests stay green on every branch.

## Review Focus

1. Region ids that don't exist (`get`/`set_math`/`delete`/MCP tools) → `KeyError`, which MCP turns into a clear error message, not a traceback. Test lives in Task 3.
2. `add_math(after=<nested inline-math id>)` → the new region goes after the top-level parent, never inside the text. Test lives in Task 3.
3. Editing the same region twice → labels still come from the very first original, not lost on the second edit. Test lives in Task 3.
4. `save` onto the source file or an existing file without `overwrite=True` → `FileExistsError`, and nothing is written. Test lives in Task 3.
5. Not a ZIP, or no `mathcad/worksheet.xml` → `ValueError` with the path in the message. CLI exit 1. Test lives in Task 3.

---

## Branch `feat/prime-harness` (from `auto/spec`)

### Task 1: Prime check harness

**Files:**
- Create: `prime_harness/PrimeCheck.csproj`, `prime_harness/Program.cs`
- Create: `prime_check.py`
- Create: `tests/test_prime.py`
- Modify: `pytest.ini` (register the `prime` marker), `README.md` (section "Checking in Mathcad Prime"), `.gitignore` (`prime_harness/bin/`, `prime_harness/obj/`)

**Interfaces:**
- Produces:
  - `prime_check.check_in_prime(mcdx_path: str, timeout: float = 900) -> PrimeResult`
  - `PrimeResult` is a dataclass: `loaded: bool`, `error: str | None`, `resaved_path: str | None`, `seconds: float`, `log: str`
  - `prime_check.prime_available() -> bool`
- C# CLI: `PrimeCheck.exe <in.mcdx> <out.mcdx>`. It prints a single JSON line `{"loaded":bool,"error":str|null,"saved":bool}`. Steps: `new ApplicationCreator()` → `Open(in)` → `Synchronize()` → `SaveAs(out)` → `Close(SaveOption.spDiscardChanges)` → `Quit` only if this run started Prime.

- [ ] Explore: check how `Ptc.MathcadPrime.Automation` is created. Look for COM registration with `wine reg query 'HKCR\Ptc.MathcadPrime.Automation.ApplicationCreator'` and at the `.xml` docs.
- [ ] Write `prime_harness/` and build it with `dotnet build -c Release`. Reference `Ptc.MathcadPrime.Automation.dll` from the install dir with `Private=false`.
- [ ] Run it by hand under Wine on a temp copy of `5.57.mcdx`. Expected: JSON with `loaded: true`, and a resaved file that exists. If it fails, diagnose the Wine/COM setup inside the time box and record the findings for the report.
- [ ] Write `tests/test_prime.py::test_sample_loads_in_prime`, marked `@pytest.mark.prime` and skipped unless `MCDX_PRIME=1` and `prime_available()`. It asserts `loaded`, and that the resaved worksheet has 27 regions.
- [ ] Implement `prime_check.py`. It:
  - copies the input to a temp dir
  - converts paths with `winepath -w`
  - runs `/opt/wine-cachyos/bin/wine <prefix dotnet.exe> PrimeCheck.dll`
  - parses the JSON line
  - enforces the timeout
- [ ] Run `MCDX_PRIME=1 python -m pytest -m prime -v`. Expected: PASS. Run the normal `python -m pytest`. Expected: prime tests skipped, the rest pass.
- [ ] Commit `feat: Prime check harness (Wine + automation API)`.

---

## Branch `feat/core-api` (from `auto/spec`)

### Task 2: Extract region logic into `mcdx_regions.py`

**Files:**
- Create: `mcdx_regions.py`. It takes `_region_to_dict` (renamed `region_to_dict`), `_parent_region`, `_describe_plot`, `_get_text_from_xaml`, `_make_xaml_flowdoc`, `RepackError`, `_editable_view`, `_original_part`, `math_from_string`, `_dict_to_region` (renamed `dict_to_region`), `_all_regions` and `_plain_attrs` (renamed `all_regions`, `plain_attrs`), plus a new `worksheet_root(base_root | None) -> Element`, which is the default-namespace-first root builder taken out of `cmd_repack`.
- Modify: `mcdx_converter.py` (import from `mcdx_regions`, keep the CLI). `tests/test_notation.py` keeps importing `math_from_string` from `mcdx_converter` (re-exported), so `feat/notation-gaps` doesn't conflict.

- [ ] Move the code. `mcdx_converter` re-exports `math_from_string`, `RepackError`, `cmd_unpack`, `cmd_repack`.
- [ ] Run `python -m pytest`. Expected: 14 passed, 8 xfailed.
- [ ] Commit `refactor: move region XML logic to mcdx_regions`.

### Task 3: `Worksheet` core

**Files:**
- Create: `mcdx_worksheet.py`, `tests/test_worksheet.py`

**Interfaces:**
- Consumes: `mcdx_regions.region_to_dict`, `math_from_string`, `RepackError`, `all_regions`, `worksheet_root`.
- Produces:
  - `Worksheet.open(path: str) -> Worksheet`
  - `ws.regions() -> list[dict]` (same dicts as `region_to_dict`, without `original_xml`)
  - `ws.region(rid: str) -> dict`
  - `ws.set_math(rid: str, text: str) -> None`
  - `ws.set_text(rid: str, text: str) -> None`
  - `ws.add_math(text: str, after: str | None = None) -> str` (returns the new id)
  - `ws.delete(rid: str) -> None`
  - `ws.dirty: bool`
  - `ws.to_bytes() -> bytes`
  - `ws.save(out_path: str | None = None, overwrite: bool = False) -> str`
  - `ws.path: str`

**Model:**
- ZIP entries are held as an ordered list of `(ZipInfo, bytes)`.
- `worksheet.xml` is parsed once.
- `_originals: dict[rid, Element]` holds deep copies of each region's first-seen math element, used for label transfer on repeated edits.
- Edits drop `resultRef`.
- Saving with `dirty=False` writes the original bytes. Otherwise `worksheet.xml` is serialized with `to_xml_bytes(root, declaration=False, pretty=False)`.
- Entries are written in original order with each entry's original `compress_type`.

New region via `add_math`:
- `region-id = str(max(all ids ever seen) + 1)`
- attributes `left`, `top`, `actualWidth="100"`, `actualHeight="20"`
- placed after the anchor's top-level region (`top = anchor.top + anchor.actualHeight + 10`, same `left`), or after the last top-level region
- `<math>` child from `math_from_string(text, "")`

- [ ] Write the failing tests in `tests/test_worksheet.py`:
  - `test_open_save_unedited_is_identical`: every ZIP entry is byte-equal to `5.57.mcdx`, and the entry order is equal.
  - `test_set_math_changes_only_that_region` (C14N, as in `test_roundtrip.py`).
  - `test_set_math_twice_keeps_labels`: region `'1'`, edit `/ 2` → `/ 3` → `/ 4`. The ids' attributes equal the original's.
  - `test_set_math_invalid_raises`: `RepackError` on `"N := (("`, and the region is unchanged.
  - `test_set_math_drops_result_ref`
  - `test_unknown_region_raises_keyerror`
  - `test_add_math_after_nested_goes_top_level`: anchor `'15'` → the new region's parent is `None`, its id is `'28'`, and it sits directly after region `'14'` in `<regions>`.
  - `test_delete_text_region_deletes_nested`: delete `'14'` → `'15'` and `'16'` are gone.
  - `test_save_refuses_overwrite`: `FileExistsError` for the source path and for an existing out path. `overwrite=True` works.
  - `test_open_rejects_non_mcdx`: `ValueError` for a text file and for a ZIP without `mathcad/worksheet.xml`.
- [ ] Run `python -m pytest tests/test_worksheet.py`. Expected: FAIL (module missing).
- [ ] Implement `mcdx_worksheet.py`.
- [ ] Run `python -m pytest`. Expected: all pass, 8 xfailed.
- [ ] Commit `feat: Worksheet core API`.

### Task 4: `mcdx` CLI, `show`, `stats`, packaging

**Files:**
- Create: `mcdx_cli.py`, `pyproject.toml`, `tests/test_cli.py`
- Modify: `mcdx_converter.py` (`main()` delegates to `mcdx_cli.main`), `README.md` (install, `show`, `stats`, git textconv), `CLAUDE.md`

**Interfaces:**
- Produces:
  - `mcdx_cli.main(argv: list[str] | None = None) -> int`, with subcommands:
    - `unpack IN OUT`
    - `repack IN OUT [--allow-fallback]`
    - `show FILE`
    - `stats PATH... [--json]`
  - `mcdx_cli.coverage(paths: list[str]) -> dict` returning `{"files": int, "math_regions": int, "roundtrip": int, "failures": [{"file", "region_id", "math_string", "reason"}], "unsupported_tags": {tag: count}}`
- `pyproject.toml`:
  - project `mcdx-converter`, version `0.2.0`
  - `requires-python >=3.10`
  - deps `lxml>=4.9`, `PyYAML>=6.0`
  - extras `dev = ["pytest>=8"]`, `mcp = ["mcp>=1.0"]`
  - `py-modules = ["mcdx_cli", "mcdx_converter", "mcdx_regions", "mcdx_utils", "mcdx_worksheet", "math_notation"]`
  - script `mcdx = "mcdx_cli:main"`

`show` format: one line per region, `"[<id>] <type>: <math_string|text|plot description first line>"`. Nested regions are indented 2 spaces and use their own id. Output is UTF-8.

- [ ] Write the failing tests:
  - `test_show_lists_all_regions` (27 lines, contains `"[11] math: N := [[33.18], [0]]"`)
  - `test_stats_counts_sample` (`math_regions == 15`, `roundtrip == 7`, `len(failures) == 8`)
  - `test_stats_json_is_valid_json`
  - `test_unpack_repack_via_cli` (exit 0)
  - `test_cli_bad_file_exits_1`
- [ ] Run. Expected: FAIL.
- [ ] Implement `mcdx_cli.py` and `pyproject.toml`. `stats` uses the same check as `tests/test_notation.py` (C14N after `math_from_string` with `original`), and records the failing region's root-level unsupported tag or the exception text as `reason`.
- [ ] Run `python -m pytest` and `pip install -e . && mcdx show 5.57.mcdx`. Expected: pass, 27 lines printed.
- [ ] Commit `feat: mcdx CLI with show/stats, pyproject packaging`.

---

## Branch `feat/mcp-server` (from `feat/core-api`)

### Task 5: MCP server

**Files:**
- Create: `mcdx_mcp.py`, `tests/test_mcp.py`
- Modify: `pyproject.toml` (script `mcdx-mcp = "mcdx_mcp:main"`, add `mcdx_mcp` to `py-modules`), `README.md` (MCP section with a Claude Code config snippet), `CLAUDE.md`

**Interfaces:**
- Consumes: `Worksheet` (Task 3), `mcdx_cli.coverage` is not needed.
- Produces: a FastMCP server named `mcdx` with these tools. They take an absolute `path` and return JSON-serializable dicts:
  - `open_worksheet(path)` → `{"path", "regions": int, "dirty": false}`
  - `list_regions(path)` → `[{"id", "type", "parent_id", "content"}]`
  - `read_region(path, region_id)` → the region dict
  - `edit_math(path, region_id, math)`
  - `edit_text(path, region_id, text)`
  - `add_math(path, math, after=None)` → `{"region_id"}`
  - `delete_region(path, region_id)`
  - `check_math(math)` → `{"ok": bool, "error": str|None, "normalized": str|None}`
  - `notation_help()` → markdown table
  - `save_worksheet(path, out_path=None, overwrite=False)` → `{"saved_to"}`
  - `close_worksheet(path, discard=False)`. Refuses to close while dirty unless `discard`.
- Session state is a module-level `dict[path, Worksheet]`. Tools on a path that isn't open open it implicitly.
- `verify_in_prime` (from the spec) is deferred: `prime_check.py` lives on the independent `feat/prime-harness` branch. The report proposes adding it once both are merged.
- Errors (`KeyError`, `RepackError`, `FileExistsError`, `ValueError`) are re-raised as `ToolError` with a plain message.

- [ ] Look up the current FastMCP API (tool decorator, `ToolError`, in-process client for tests) with context7.
- [ ] Write the failing tests. They call the tool functions through the in-process FastMCP client, or directly if the SDK has no client:
  - `test_open_list_read`
  - `test_edit_and_save_roundtrip` (save to a temp path, reopen, the edit is present)
  - `test_save_without_overwrite_refuses`
  - `test_bad_math_returns_tool_error`
  - `test_unknown_region_tool_error`
  - `test_check_math`
- [ ] Implement `mcdx_mcp.py`.
- [ ] Run `python -m pytest`. Expected: pass. Smoke test: `mcdx-mcp` starts on stdio and answers `tools/list` (a short script using the SDK's stdio client).
- [ ] Commit `feat: MCP server over the Worksheet core`.

---

## Branch `feat/notation-gaps` (from `auto/spec`)

Each task: remove the gap's region ids from `KNOWN_GAPS`, run `python -m pytest tests/test_notation.py` (expect FAIL), fix `math_notation.py` in all four directions, run the full suite (expect pass), check the string form by hand, then commit `fix(notation): <gap>`.

### Task 6: Negative literals (regions 18 and 20 for this part)

- [ ] `ml:real` with a leading `-` prints as `-1`. Inside a matrix, and where the parser sees unary minus applied directly to a NUMBER, it builds `Real("-1")` instead of `neg(1)`. Outside matrices, `-x` stays `neg`.
- [ ] Find out from the sample whether Prime writes negative literals outside matrices. If the sample doesn't show it, keep `neg` outside matrices.

### Task 7: Implicit multiplication `ml:scale` (region 1)

- [ ] `scale(a, b)` prints as juxtaposition `2π` (number followed by identifier, no space). The tokenizer/parser reads NUMBER directly followed by IDENT (no `*`) as `scale`. `2 * π` stays `mult`.

### Task 8: Evaluated definition RHS (regions 16, 19, 20)

- [ ] `define(lhs, eval(expr, unitOverride(placeholder)))` prints as `lhs := expr =`. The parser accepts a trailing `=` with an empty right side after a `:=` right-hand side and builds `Eval`. `_ast_to_mathml` emits the `eval` + `unitOverride` wrapper inside `define`.

### Task 9: Implied grouping vs `ml:parens` (regions 2, 3, 15)

- [ ] Explicit `ml:parens` print as `(...)`. Grouping that precedence requires but that has no `ml:parens` needs a distinct form that parses back without a `Parens` node. Use `{...}` for implied grouping and keep `(...)` for `ml:parens`. Update the README table.
- [ ] Confirm that every currently passing region still passes. Expected end state: `tests/test_notation.py` is 15 passed, 0 xfailed.

---

### Task 10: Prime verification and report (on `auto/spec`)

**Files:**
- Create: `docs/superpowers/2026-12-14-autonomous-run-report.md`

- [ ] For each feature branch, produce an edited `.mcdx`:
  - core: `set_math` region 11, `add_math` after region 11, `delete` region 25
  - notation: unpack, edit region 1, repack
- [ ] Run each through `check_in_prime` from the harness branch, using a scratch merge in a temp worktree, never a branch the user will merge.
- [ ] Record `loaded` per file and diff Prime's resave against ours. Where Prime normalizes our new or edited regions differently, note the attributes it adds.
- [ ] Write the report: per branch, what it adds, how to try it, test results, Prime status, known issues, and merge order. Commit it on `auto/spec`.
