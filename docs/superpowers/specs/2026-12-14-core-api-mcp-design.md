# MCDX Converter: core API, everyday CLI, MCP server, Prime check

Date: 2026-12-14. Status: draft for approval (builder-checked).

## Intent

The end goal is two ways to use the converter:

1. An everyday tool for reading and editing Mathcad Prime `.mcdx` worksheets as text.
2. An MCP server, so an LLM agent can open a worksheet, read its math, edit it and save it.

This work runs unattended on a separate worktree. Each feature lands on its own branch. When the user is back, all features are presented together and the user decides what to merge into `main`.

## Goals

- **Core library.** A `Worksheet` object that loads an `.mcdx`, lists and reads regions, edits math and text, adds and deletes math regions, and saves. It gives the same guarantees `repack` gives today:
  - unedited regions are written back verbatim, and nothing edited means a byte-identical file
  - edited math keeps its `ml:id` labels
  - unparseable math is an error, not a silent fallback
  - nested inline-math regions stay inside their text region

  `unpack` and `repack` are rebuilt on top of this core.
- **Everyday CLI.** An installable `mcdx` command (`pyproject.toml`) with:
  - `unpack` and `repack`, as today
  - `show`, which prints a worksheet as readable text: one line per region (id, type, math string or text)
  - `stats`, which reports notation coverage over files or directories: how many math regions round-trip, and which ML tags are unsupported
  - documented `git diff` textconv setup that uses `show`

  `python3 mcdx_converter.py unpack|repack` keeps working.
- **MCP server.** A stdio server (`mcdx-mcp`) built on the core. Its tools:
  - `open_worksheet`, `list_regions`, `read_region`
  - `edit_math`, `edit_text`, `add_math`, `delete_region`
  - `save_worksheet`
  - `check_math`, which parses a string without editing anything
  - `notation_help`, which returns the supported notation table
  - when the Prime check is available, `verify_in_prime`

  Worksheets are held in memory per session by path, and nothing is written until `save_worksheet` is called.
- **Prime check.** A harness that opens an `.mcdx` in the user's Mathcad Prime 12 under Wine through the official automation API. It synchronizes (recalculates), saves a copy, closes, and reports whether the file loaded and what Prime re-saved. It is used to check the output of every other branch. It is exposed as a Python function, an opt-in pytest marker (`prime`), and an optional MCP tool.
- **Notation gaps.** Close the 4 known gaps from `tests/test_notation.py`:
  - implicit multiplication (`ml:scale`)
  - implied grouping vs explicit `ml:parens`
  - `ml:eval` wrapper on a definition's right-hand side
  - negative real literals

## Non-goals

- Editing plots, units, programming blocks or Excel components. These stay verbatim and read-only.
- Adding text, plot or other non-math regions.
- Running the Prime check on native Windows. The harness targets Linux + Wine now. The core and CLI stay platform-independent.
- Publishing to PyPI, pushing branches, or merging anything into `main`.

## Anti-goals: failures even if it "works"

- Any path that silently changes content the user did not edit.
- MCP tools that write to disk without an explicit save, or that overwrite the source file unless asked.
- Breaking the existing `unpack`/`repack` behaviour or the golden tests.
- Branches that can't be merged independently, apart from the stated stacking.

## Constraints

- Python 3.10+, `lxml`, `PyYAML`. The MCP SDK (`mcp` package, FastMCP API) is an optional extra (`pip install .[mcp]`), so the core does not depend on it.
- Prime 12.0.0.1 runs under Wine:
  - prefix `~/.local/share/wineprefixes/mathcad`
  - install `drive_c/Program Files/PTC/Mathcad Prime 12.0.0.1`
  - .NET 8 runtime inside the prefix, `/usr/bin/dotnet` SDK on Linux

  Prime runs with `/opt/wine-cachyos/bin/wine`, and the harness must use that same Wine build, because two Wine builds cannot share one wineserver. The Linux `dotnet` SDK is 10.0, so the harness targets `net8.0-windows` to match the runtime in the prefix. Prime is slow. The automation API (`Ptc.MathcadPrime.Automation`) can Open, Synchronize, Save/SaveAs and Close. It cannot create math, so new probe worksheets can only be authored through the GUI, if at all.
- If Prime misbehaves under Wine, investigating and fixing the Wine setup is in scope. The user's Prime install and license must not be damaged: no reinstalling and no deleting prefix data.
- Work happens in the worktree `../MCXD-Converter-auto`. Nothing is pushed.

## Approaches

- **A. Shared core first (chosen by the user).** Build the `Worksheet` core, then put the CLI and the MCP server on top. Build the Prime check and the notation fixes in parallel.
  - Pro: nothing is written twice, and the MCP tools get per-region editing for free.
  - Con: the MCP server arrives after the core.
- **B. MCP server first, wrapping the current CLI functions.** Usable sooner, but the MCP tools need per-region editing the CLI doesn't have. It would be rebuilt on a core later.
- **C. Correctness first (Prime check + notation) before features.** The most trustworthy output, but no MCP server or new CLI by the time the user is back.

## Decided

- Order and shape follow approach A.
- **Branches.** All branch from `auto/spec`, which holds this doc:
  - `feat/core-api`: core + CLI (`show`, `stats`, textconv) + `pyproject.toml`
  - `feat/mcp-server`: stacked on `feat/core-api`
  - `feat/prime-harness`: independent
  - `feat/notation-gaps`: independent

## Left to the builder (calls made by the writer, marked)

- *(writer's call)* **Modules stay flat at the repo root.** New modules are `mcdx_worksheet.py`, `mcdx_cli.py`, `mcdx_mcp.py` and `prime_check.py`, packaged with `py-modules`. No files are moved, so `feat/notation-gaps` (edits `math_notation.py`) and `feat/core-api` don't conflict on renames.
- *(writer's call)* **New math regions:**
  - region-id: max existing id + 1
  - placement: below the anchor region (`top = anchor.top + anchor.actualHeight + 10`, same `left`), or at the end of the worksheet
  - no `resultRef`, because Prime computes results on recalculation

  The Prime check verifies that Prime accepts such regions. If it doesn't, the minimum attributes Prime needs are found by comparing against a Prime-saved file.
- *(writer's call)* **The Prime harness** is a small C# console project (`net8.0-windows`, COM interop through the shipped `Ptc.MathcadPrime.Automation.dll`), built with the Linux `dotnet` SDK and run with the prefix's `dotnet.exe` under Wine. It takes input and output paths and prints JSON. The Python wrapper converts paths with `winepath`. Timeouts are generous. If COM automation doesn't work under Wine, the fallback is to launch `MathcadPrime.exe <file>` and inspect the window or the logs. Findings are written up either way.
- *(writer's call)* **Notation gap encodings:**
  - implicit multiplication is shown as juxtaposition (`2π`, `2 x`)
  - only `ml:parens` produce parentheses in the text, and precedence is handled so that required grouping round-trips. The exact rule is settled by the tests.
  - definition `eval` is shown as `H := [[...]] =`, or the closest syntax that parses unambiguously
  - negative literals inside matrices print as `-1` and parse back to `ml:real -1`

  The golden xfails must turn into passes, and existing passes must not regress.
- *(writer's call)* **The Prime check does not block other branches.** It is best-effort and time-boxed, about 2 hours including fixing Wine. Branches that couldn't be checked in Prime are marked "not verified in Prime" in the report.
- *(answered: the user asked for e2e testing in their running Prime)* **Running Prime unattended.** The harness runs Prime on the user's desktop session under Wine, and only on temporary copies, never on the user's own files. It must not change Prime settings or the license configuration.
- *(writer's call)* **Edit semantics in the core:**
  - Editing or deleting a math region drops that region's `resultRef`, so Prime recalculates instead of showing a stale result. Orphaned entries in `result.xml` are left in place, which the Prime check confirms is harmless.
  - Deleting a text region deletes its nested inline-math regions.
  - `edit_text` keeps nested regions.
  - Region ids are never reused: new id = 1 + the highest id seen in the file or this session.
- *(writer's call)* **MCP write safety:**
  - `save_worksheet(path, out_path=None, overwrite=False)`: writing to the source file, or to any existing file, requires `overwrite=True`.
  - No directory allow-list; the MCP client's own permissions cover that.
  - A Python venv is created in the worktree, and `mcp` is installed from PyPI there.
- *(writer's call)* **`stats` metric:** a math region counts as round-tripping when MathML → text → MathML (with label transfer) is exactly the same XML as the original, the same check as `tests/test_notation.py`. Unsupported ML tags are those that `mathml_to_ast` can't convert, or that make the round trip fail, collected per tag with counts.
- *(writer's call)* **Report location:** the report is committed on `auto/spec` at the end. Merging a feature branch therefore doesn't bring it along. Independent branches merge in any order; `feat/mcp-server` needs `feat/core-api` first.
- Test layout, MCP tool argument shapes and CLI flag names are up to the builder.

## Presentation when the user is back

A report at `docs/superpowers/2026-12-14-autonomous-run-report.md` on the last branch. For each branch it gives:

- what it adds
- how to try it (commands)
- test results
- what was verified in Prime and what wasn't
- known issues
- the merge order (`feat/core-api` before `feat/mcp-server`)

The same summary is given in chat.
