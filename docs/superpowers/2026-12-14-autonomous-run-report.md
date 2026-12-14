# Autonomous run, 2026-12-14: what's new and what to merge

Everything lives in the worktree `../MCXD-Converter-auto`, on local branches. Nothing is pushed or merged into `main`.

## Branches at a glance

| Branch | Base | Adds | Tests | Checked in Prime 12 |
|---|---|---|---|---|
| `feat/prime-harness` | `main` (via `auto/spec`) | Opens files in your real Prime under Wine: load, recalculate, re-save | 3 opt-in Prime tests | yes |
| `feat/core-api` | `main` | `Worksheet` Python API, `mcdx` command (`show`, `stats`), text read from XAML packages, packaging | 43 | yes: edit math, edit text, add regions |
| `feat/mcp-server` | `feat/core-api` | `mcdx-mcp` MCP server (11 tools) | 53 | yes, through the core |
| `feat/mcp-prime-tool` | `feat/mcp-server` + `feat/prime-harness` | MCP tool `verify_in_prime` | 57 with Prime | yes |
| `feat/notation-gaps` | `main` | All 15 sample math regions round-trip exactly (was 7) | 37 | yes |

Merge order: `feat/mcp-server` needs `feat/core-api`, and `feat/mcp-prime-tool` needs both `feat/mcp-server` and `feat/prime-harness`. Otherwise any order and any subset works. I checked every branch merged alone onto `main`, all of them in two different orders, and the full combination. There were no conflicts, and all 80 tests pass together, including the Prime tests.

To merge everything:

```bash
git merge feat/notation-gaps feat/mcp-prime-tool   # brings core-api, mcp-server, prime-harness along
```

## `feat/prime-harness`: check files in Mathcad Prime

- **What:** `prime_check.check_in_prime(path)` copies the file to a temp dir. It opens the copy in your running Prime through PTC's automation API (`Ptc.MathcadPrime.Automation`: Open, Synchronize, SaveAs, Close), and reports `loaded`/`saved`/`error` plus the path of Prime's re-saved copy. A small C# console app in `prime_harness/`, built automatically with the Linux `dotnet` SDK and run with the prefix's .NET 8 under `/opt/wine-cachyos` Wine, does the Prime side. It attaches to the running Prime and takes under a second per file.
- **Try:** `MCDX_PRIME=1 python -m pytest -m prime`
- **Wine findings (no changes to your Prime install were needed):**
  - **Wine segfaults (exit -11) at startup when its stdin is a pipe**, which is how a heredoc-fed script or an MCP server runs it. This also caused occasional `winepath` crashes. Fix: the harness runs Wine with `stdin=/dev/null`, and paths are mapped through the prefix's `Z:` drive instead of `winepath`.
  - **.NET in the prefix can't load ICU.** The harness died with "Could not load ICU data" whenever an exception message had to be formatted, i.e. exactly when Prime rejected a file. Fix: `InvariantGlobalization`.
  - **`Open()` returns null for a file Prime refuses.** The harness now reports that as `loaded=false`.
- **Comparing:** when Prime saves, it rewrites every part, re-lays out regions (different `actualWidth` etc. under Wine fonts) and renumbers region ids. So compare math content (`math_by_region`) against Prime's re-save of the original, never raw bytes.
- **Known issue:** when Prime refuses a file, an error dialog may stay open in the Prime window. Later runs worked regardless.

## `feat/core-api`: Worksheet API, `mcdx` command, packaging

- **`Worksheet`** (`mcdx_worksheet.py`) has `open`, `regions`, `region`, `set_math`, `set_text`, `add_math(text, after=)`, `delete`, `to_bytes` and `save(out, overwrite=)`.
  - Unedited saves write the original bytes. Edits keep labels across repeated edits and drop stale `resultRef`s, and ZIP entry order and compression are kept.
  - Region ids are never reused.
  - Existing files are never overwritten without `overwrite=True`.
- **`mcdx` command** (`pip install -e .`): `unpack`, `repack`, `show` and `stats`.
  - `show` prints one line per region, with inline math indented.
  - `show` doubles as a git textconv, so `git diff` shows changed math. Setup is in the README; I tried it in a throwaway repo.
  - `stats` reports notation coverage over files or folders, with the MathML tags involved in failures (`--json` available).
- **Text was read wrongly before.** Prime keeps a text region's text in `mathcad/xaml/FlowDocumentN.XamlPackage`, and the `FlowDocument` in `worksheet.xml` is an empty placeholder. So every text region showed up empty in YAML. Text is now read from the package. Tested in Prime: if the placeholder has content, Prime uses it and writes it back into the package. Editing text therefore still goes into the placeholder, as plain text in the region's font.
- **Checked in Prime:**
  - edit math
  - edit text, including text with inline math (inline math stays in place)
  - add math regions (after a region, after inline math, at the end)
  - new function, indexed and plain definitions
- **Found in Prime and fixed:**
  - Deleting an inline math region on its own makes Prime refuse the file, so `delete` now refuses that.
  - Prime labels newly defined identifiers `labels="*"`. The core now does the same, so Prime re-saves our new regions unchanged.
- **Not done:**
  - `unpack`/`repack` are not rebuilt on top of `Worksheet`. They share its region logic (`mcdx_regions.py`), but repack still zips the assets folder in directory order. Prime opens those files fine.

## `feat/mcp-server`: `mcdx-mcp`

- **Tools:**
  - `open_worksheet`, `list_regions`, `read_region`
  - `edit_math`, `edit_text`, `add_math`, `delete_region`
  - `check_math`, `notation_help`
  - `save_worksheet` (replacing a file needs `overwrite=true`)
  - `close_worksheet` (refuses unsaved edits unless `discard=true`)
- **Behaviour:** worksheets stay in memory per path until saved. Errors come back as tool errors the model can read. Tools return typed results, so clients get output schemas.
- **SDK:** built on MCP Python SDK **v2** (`mcp>=2.3`, `MCPServer`; there is no `FastMCP` in v2), as the optional extra `pip install -e ".[mcp]"`.
- **Try:** `claude mcp add mcdx -- "$(pwd)/.venv/bin/mcdx-mcp"`
- **Testing:** tested in-process and over real stdio. Not tried inside Claude Code or Claude Desktop yet.

## `feat/mcp-prime-tool`: `verify_in_prime`

- **What:** an MCP tool that opens the worksheet's current state, unsaved edits included, in Prime. It reports `loaded`, `error`, and which math regions Prime re-encoded: `math` if they read differently, `attributes` if only labels or similar differ.
- **Matching:** regions are compared by position, because Prime renumbers ids.
- **Registration:** the tool is only registered when `prime_check.py` is present.
- **End-to-end run on the fully merged code:** I edited math using the new notation, added `A := 2π * f(0)` and `A =`, and edited text. Prime loaded it and changed nothing (`changed_by_prime: []`).

## `feat/notation-gaps`: notation now covers the whole sample

| Before | After | Prime encoding |
|---|---|---|
| `2 * π` (was really `scale`) | `2π` | `ml:scale` implicit multiplication |
| `e^(-x / 2)` (parens added, Prime had none) | `e^{-x / 2}` | `{}` = grouping Prime only implies; `()` = explicit `ml:parens` |
| `H := [[0], [f(0)]]` (eval lost) | `H := [[0], [f(0)]] =` | definition that shows its value (`ml:eval`) |
| `[[1], [-1]]` (became `neg(1)`) | `[[1], [-1]]` | `-1` is `ml:real -1`, which is how Prime stores typed numbers; `neg(1)` is explicit negation |

- **Precedence fix:** `-x^2` now parses as `-(x^2)`; it was `(-x)^2`. Unary minus now binds looser than `^`.
- **Coverage:** `mcdx stats 5.57.mcdx` gives 15/15 (100%), up from 7/15. An edit using all the new forms loads in Prime, and Prime keeps them byte-for-byte in the math.
- **Old README claims:** the old README listed `pi` and `inf` as constants. They were never translated (`pi` became an identifier named "pi"), so the new table lists `π` and `∞` only.

## Other things worth knowing

- Prime renumbers region ids in document order on save. Ids are stable only within one file version (README, MCP instructions).
- `mcdx stats` on your own worksheets is the quickest way to find the next notation gaps. The sample alone no longer shows any.
- During the run I also fixed my own mistakes:
  - Harness build output had been committed on the core branches. I removed it from their history (local branches only), and `.gitignore` now covers it.
  - One commit briefly went to the wrong branch while switching. It's corrected, and every branch's content was re-checked afterwards.

## Ideas for next

1. Run `mcdx stats` over a folder of your real worksheets and pick the most common failing tags (units, programming blocks and plots are likely).
2. Use `verify_in_prime` as an automatic gate in `repack` (`--verify`).
3. Get the computed values Prime writes into `result.xml` after recalculating, so the MCP server can answer "what is A now?".
4. Rebuild `repack` on `Worksheet` (ZIP entry order, one code path).
