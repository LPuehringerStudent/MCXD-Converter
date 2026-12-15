# MCDX Converter

Convert Mathcad Prime `.mcdx` files into editable text and back again.

Mathcad Prime stores worksheets in a ZIP-based OPC format with XML math expressions. This tool lets you **unpack** a `.mcdx` into a human-readable YAML representation, edit the math with any text editor, and **repack** it into a valid `.mcdx` that Mathcad Prime can open.

## Requirements

- Python 3.10+
- `lxml`
- `PyYAML`

Install dependencies:

```bash
pip install lxml pyyaml
```

Or use the provided virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Or install the `mcdx` command (into the active environment):

```bash
pip install -e .            # add [dev] for pytest
```

## Usage

`mcdx <command>` and `python3 mcdx_converter.py <command>` are the same tool.

### Look at a worksheet

```bash
mcdx show input.mcdx
```

```
[0] text: 5.57
[1] math: f(x) := 1 / sqrt(2 * π) * e^(-(x^2 / 2))
[11] math: N := [[33.18], [0]]
[14] text: < 0 ->
  [15] math: f''(0) -> -sqrt(2) / (2 * sqrt(π))
```

Inline math inside a text block is indented under it. `mcdx show --script` prints the math and text as a script (below) instead.

### Create a worksheet

```bash
mcdx new empty.mcdx                    # blank worksheet, Prime's default settings
mcdx new fall.mcdx --from fall.txt     # built from a script ("-" reads stdin)
```

A script lists the regions from top to bottom, one per line: math in the [text notation](#edit-the-worksheet), or text when the line starts with `"` (as when you type `"` in Prime). Consecutive `"` lines are one text region with one paragraph each; a blank line ends it. Lines starting with `#` are ignored.

```
" Free fall
" (no air resistance)
g := 9.81
h(t) := g * t^2 / 2
" Height after 3 s
h(3) =
```

Nothing is written if a line doesn't parse; every bad line is reported with its number. Existing files are only replaced with `--force`. New regions are stacked on Prime's 5 mm grid, sized by an estimate from their math (fractions, matrices, derivatives, keyword lists and `=` results that show a matrix are taller), so they don't overlap; Prime replaces the estimates with the real sizes when it saves. Write `expr ->` to let Prime fill in a symbolic result.

`mcdx show --script sheet.mcdx > sheet.txt` goes the other way. A script holds only math and text: plots become comments, and layout and text formatting are not part of it.

### Diff worksheets in git

`show` doubles as a git text converter, so `git diff` and `git log -p` show changed math instead of "binary files differ":

```bash
git config diff.mcdx.textconv "mcdx show"
echo "*.mcdx diff=mcdx" >> .gitattributes
```

### Notation coverage

```bash
mcdx stats path/to/worksheets/          # or --json
```

This reports how many math regions survive the text notation unchanged, which MathML tags are involved in the failures, and lists each failing region. Use it on your own worksheets to see what the notation does not cover yet.

### Check against Prime's schemas

```bash
mcdx validate sheet.mcdx more/worksheets/   # exit 0 valid, 1 problems, 2 no schemas
```

Mathcad Prime ships the XML schemas of its file format inside its own `Ptc.Core.dll`. `mcdx validate` reads them from the installed Prime (no Prime process needed), extracts them once into `~/.cache/mcdx/schemas/` and checks every XML part of the package against them, printing `part:line: message` for each problem. The schemas stay on your machine; nothing of PTC's is part of this repository. The DLL is found in `WINEPREFIX`, `~/.local/share/wineprefixes/*`, `~/.wine` or `%ProgramFiles%\PTC\Mathcad Prime *`; set `MCDX_PTC_CORE` to point at it directly. `mcdx repack` runs the same check on its output and warns if it fails.

### Unpack a `.mcdx` file

```bash
mcdx unpack input.mcdx output_directory/
```

This creates:
- `output_directory/worksheet.yaml` — editable representation of all worksheet regions
- `output_directory/assets/` — all other files from the `.mcdx` ZIP (settings, results, XAML, etc.)
- `output_directory/.original.mcdx` — a copy of the source file; repack builds on it, so the file keeps its internal order, and an unedited repack gives back the identical file

### Edit the worksheet

Open `worksheet.yaml` in any text editor. Math regions appear as readable strings like:

```yaml
- type: math
  region_id: '1'
  math_string: f(x) := 1 / sqrt(2 * π) * e^(-(x^2 / 2))
```

You can modify `math_string` directly. Math written inline in a text block appears as its own region with `parent_region_id` pointing at the text region; it stays inside that text on repack. Supported notation includes:

| Notation | Meaning |
|----------|---------|
| `x := expr` | Definition |
| `f(x) := expr` | Function definition |
| `H := [[a], [b]]` | Matrix definition (rows of columns) |
| `W[i] := expr` | Indexed variable definition |
| `x := expr =` | Definition that also shows its value |
| `expr =` | Numeric evaluation |
| `x = 3` | Equality (e.g. an equation to solve) |
| `expr -> result` | Symbolic evaluation; `expr ->` leaves the result to Prime |
| `expr \| solve x -> result` | Symbolic evaluation with command |
| `eqs \| solve a b c, float 3 -> r` | Several commands, a keyword with several variables |
| `x := eqs \| solve x -> r =` | Symbolic evaluation whose value is also shown |
| `g(a, b)`, `root(f(x), x, 0, 3)` | Call with several arguments |
| `t.max` | Name with a literal subscript (t<sub>max</sub>), typed as in Prime |
| `derivative(f(x), x)` | First derivative |
| `derivative(f(x), x, 2)` | Higher-order derivative |
| `integral(f(x), x, a, b)` | Definite integral |
| `limit(f(x), x, ∞)` | Limit |
| `sqrt(x)`, `nthroot(n, x)` | Roots |
| `2π`, `3x^2` | Implicit multiplication (number followed by a term) |
| `-1` | Negative number; `-x` is negation, `neg(1)` negation of a number |
| `{a + b} / 2`, `e^{-x / 2}`, `a + {b + c}` | Grouping that Prime implies (fraction, exponent, right-nested sums from symbolic results); not shown in Prime |
| `(a + b) / 2` | Explicit parentheses, shown in Prime |
| `π`, `e`, `∞` | Constants |
| `x ≡ expr` | Global definition |
| `s := 5km`, `T := 20°C`, `v := 3m / s` | Units: a number followed by a unit (Prime recognizes unit names itself; a variable of the same name wins, as when typing) |
| `s / t = _ km / hr` | Evaluation shown in the given units (`_` stands for the value) |
| `i := 0..10`, `x := 0, 0.5..2` | Range; the second value sets the step |
| `a < b`, `a ≤ b`, `a ≥ b`, `a ≠ b` | Comparisons (`<=`, `>=`, `!=` work too) |
| `a ∧ b`, `a ∨ b`, `¬a` | And, or, not (`¬` binds like a minus sign: `¬(a ≠ b)`) |
| `"text"` | String |
| `f(x) := {t ← x; t + 1}` | Program: statements separated by `;` (`:=` inside a block works too) |
| `{if c {a} elseif d {b} else {e}}` | Conditional statement (the `if(c, a, b)` function is unchanged) |
| `{for i ∈ 1..n {s ← s + i}; s}` | For loop (`in` works for `∈`) |
| `{while k < n {k ← k + 1}; k}` | While loop |
| `return x`, `break`, `continue` | Leave the program, the loop, or this round of it |
| `{try {1 / x} catch {0}}` | On error |
| `{5;}` | A program of one expression (`{5}` is just grouping) |

Precedence, from loosest: `:=`, `->`, `\|`, `=`/`>`, `+`/`-`, `*`/`/`/implicit multiplication, unary minus, `^`. So `-x^2` is `-(x^2)`. Operators are read left to right (`a = b = c` is `(a = b) = c`, as Prime stores chained equations).

Built-ins Prime only accepts with its keyword label (`root`, `if`, `clear`, `maximize`, `minimize`, `find`/`Find`, `minerr`/`Minerr`, `odesolve`, `pdesolve`) get that label automatically; other built-in functions need none.

If the tool can't parse a modified math string, repack stops with an error and writes nothing. Pass `--allow-fallback` to keep that region's original math instead (with a warning).

### Repack to `.mcdx`

```bash
mcdx repack output_directory/ output.mcdx
```

The resulting `output.mcdx` is a valid Mathcad Prime document. Repack compares each region with the unpacked `assets/mathcad/worksheet.xml`: regions you did not edit are copied over verbatim, and if nothing was edited the output is the original file byte-for-byte. Edited math keeps the identifier labels (variable/constant) of the original. Files you change, add or delete in `assets/` are changed, added or deleted in the package. Repack uses the same core as the Python API (`Worksheet.apply_regions`).

## Example

```bash
# Unpack
python3 mcdx_converter.py unpack my_sheet.mcdx my_sheet_edit/

# Edit my_sheet_edit/worksheet.yaml in your favorite editor...

# Repack
python3 mcdx_converter.py repack my_sheet_edit/ my_sheet_modified.mcdx
```

## What is preserved

- **Math regions**: Converted to editable strings. Unedited regions are written back exactly as they were.
- **Text regions**: Plain text is extracted (from the region's XAML package in `mathcad/xaml/`) and editable. Unedited text keeps its formatting; edited text becomes plain text in the region's font, which Prime 12 accepts.
- **Plot regions**: Preserved exactly via original XML (plot editing is not yet supported in YAML).
- **All other files** (settings, results, headers, footers, relationships): Copied unchanged from `assets/`.

## Limitations

- Not every Mathcad construct has a text form yet: plots, solve blocks, "also if" in programs, unit names containing `/` (custom units such as `km/h`), embedded Excel components and other components are preserved but not editable as text.
- `result.xml` (cached calculation results) is preserved as-is. Mathcad Prime will recalculate the sheet if the cached results are stale.
- Editing a math region rebuilds it from the text notation. Some constructs come back as an equivalent but differently encoded expression (for example `2π` as an explicit multiplication); `tests/test_notation.py` lists the known gaps.

## MCP server

`mcdx-mcp` lets an MCP client (Claude Code, Claude Desktop, …) open, read, edit and save worksheets.

```bash
pip install -e ".[mcp]"
claude mcp add mcdx -- "$(pwd)/.venv/bin/mcdx-mcp"      # Claude Code
```

Or in an MCP config file:

```json
{ "mcpServers": { "mcdx": { "command": "/path/to/MCXD-Converter/.venv/bin/mcdx-mcp" } } }
```

| Tool | What it does |
|------|--------------|
| `open_worksheet(path)` | open a `.mcdx` (absolute path) |
| `new_worksheet(path, script?, overwrite?)` | start a blank worksheet for `path`, optionally filled from a script (see "Create a worksheet") in one call; written by `save_worksheet` |
| `list_regions(path)` | id, type, parent (for inline math) and content of every region |
| `read_region(path, region_id)` | all fields of one region |
| `edit_math(path, region_id, math)` | replace an expression; fails cleanly if it doesn't parse |
| `edit_text(path, region_id, text)` | replace a text region's text; lines and words that stay keep their formatting (bold, italic, ...) |
| `add_math(path, math, after?)` | add a math region below another (or at the end) |
| `add_text(path, text, after?, like?)` | add a text region (one paragraph per line); `like` copies the formatting of an existing text region, e.g. a section heading |
| `delete_region(path, region_id)` | delete a region |
| `check_math(math)` | validate an expression without touching a file |
| `notation_help()` | the notation table |
| `validate_worksheet(path)` | check the current state against Prime's XML schemas (see "Check against Prime's schemas"); fast, Prime need not run |
| `save_worksheet(path, out_path?, overwrite?)` | write to disk; replacing a file needs `overwrite=true`. Works like "Save As": afterwards the worksheet is open under `out_path` and `path` is the untouched file on disk. Reports `schema_issues` (`null` when no Prime install provides the schemas) |
| `close_worksheet(path, discard?)` | forget a worksheet; refuses unsaved edits unless `discard=true` |
| `verify_in_prime(path)` | calculate the current state (unsaved edits included) in Mathcad Prime: `results` lists the value (or Prime's error message) of every region that shows one, such as `x =`; also reports whether Prime accepted the file, which math regions it re-encoded (labels Prime marks as contextual are ignored) and which text regions it changed or dropped. Needs Prime running (see "Checking in Mathcad Prime") |

Edits stay in memory until `save_worksheet`. Errors (bad math, unknown region, existing file) come back as tool errors the model can read and correct.

## Python API

```python
from mcdx_worksheet import Worksheet

ws = Worksheet.open("sheet.mcdx")
for r in ws.regions():                       # same fields as in worksheet.yaml
    print(r["region_id"], r["type"], r.get("math_string") or r.get("text"))
ws.set_math("11", "N := [[1], [2]]")         # RepackError if it doesn't parse; region unchanged
new_id = ws.add_math("z := N[1] * 2", after="11")
ws.add_text("7) Summary", after=new_id, like="21")  # formatted like heading 21
ws.set_text("0", "Results")
ws.delete("12")                              # inline math inside text can't be deleted alone
ws.save("sheet-edited.mcdx")                 # existing files need overwrite=True

new = Worksheet.new("fresh.mcdx")            # blank; nothing written until save()
new.add_math("x := 3")
new.save()

from mcdx_script import worksheet_from_script, worksheet_to_script
worksheet_from_script('" Title\nx := 3\nx^2 =', "from-script.mcdx").save()
print(worksheet_to_script(Worksheet.open("sheet.mcdx")))
```

Saving to another path works like "Save As": `ws.path` becomes that path. Prime renumbers region ids in document order when it saves, so ids are only stable within one file version.

Values Prime calculated are stored in the file (as of Prime's last save):

```python
from mcdx_results import results_by_region
results_by_region("sheet.mcdx")["16"]   # RegionResult(status='Synchronized', value='[[0], [0.3989422804014327]]', error=None)
```

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests use `5.57.mcdx` as a golden file: an unedited round trip must be byte-identical, an edit may only change the edited region, and every math region must survive MathML → text → MathML. Regions that don't yet are listed in `KNOWN_GAPS` in `tests/test_notation.py` as strict xfails, so fixing one forces its entry to be removed.

## Checking in Mathcad Prime

`prime_check.py` opens a file in a real Mathcad Prime (tested with Prime 12 under Wine on Linux) through Prime's automation API. Prime opens a temporary copy, recalculates it and saves it again. Prime has to be running, and the .NET 8 SDK is needed to build the small C# harness in `prime_harness/` (it is built automatically on first use).

```python
from prime_check import check_in_prime, math_by_region
result = check_in_prime("edited.mcdx")        # PrimeResult(loaded, saved, error, stage, resaved_path, ...)
math_by_region(result.resaved_path)           # region-id -> canonical math XML, layout ignored
```

The end-to-end tests are opt-in:

```bash
MCDX_PRIME=1 python -m pytest -m prime
```

Configuration lives in environment variables: `MCDX_WINE` (Wine binary, default `/opt/wine-cachyos/bin/wine`), `WINEPREFIX` (default `~/.local/share/wineprefixes/mathcad`) and `MCDX_PRIME_DIR`. When Prime re-saves a file it rewrites every part and re-lays out regions, so compare math content (`math_by_region`) against Prime's re-save of the original, not against the original bytes.

Known problem of Prime 12 under Wine: calculating a matrix inverse (`M^{-1} =`) crashes Prime ("internal error in the .NET Runtime", exit code 0xc0000025), whatever the file looks like. Keep inverses out of files checked this way; `check_in_prime` then reports `RPC call failed` and Prime has to be restarted.

## Files

- `mcdx_converter.py` — Main CLI tool (unpack / repack)
- `math_notation.py` — Bidirectional MathML ↔ readable string converter
- `mcdx_utils.py` — ZIP/OPC and XML helpers
- `mcdx_schema.py` — validation against the XSDs embedded in the installed Prime
- `mcdx_results.py` — calculated values and errors stored in `mathcad/result.xml`
- `mcdx_blank.py`, `mcdx_layout.py`, `mcdx_script.py` — blank worksheets, size estimates for new regions, scripts
- `prime_check.py`, `prime_harness/` — end-to-end check in Mathcad Prime (Wine + automation API)
