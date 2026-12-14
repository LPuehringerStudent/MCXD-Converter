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

## Usage

### Unpack a `.mcdx` file

```bash
python3 mcdx_converter.py unpack input.mcdx output_directory/
```

This creates:
- `output_directory/worksheet.yaml` — editable representation of all worksheet regions
- `output_directory/assets/` — all other files from the `.mcdx` ZIP (settings, results, XAML, etc.)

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
| `expr -> result` | Symbolic evaluation |
| `expr \| solve x -> result` | Symbolic evaluation with command |
| `derivative(f(x), x)` | First derivative |
| `derivative(f(x), x, 2)` | Higher-order derivative |
| `integral(f(x), x, a, b)` | Definite integral |
| `limit(f(x), x, ∞)` | Limit |
| `sqrt(x)`, `nthroot(n, x)` | Roots |
| `2π`, `3x^2` | Implicit multiplication (number followed by a term) |
| `-1` | Negative number; `-x` is negation, `neg(1)` negation of a number |
| `{a + b} / 2`, `e^{-x / 2}` | Grouping that Prime implies (fraction, exponent); not shown in Prime |
| `(a + b) / 2` | Explicit parentheses, shown in Prime |
| `π`, `e`, `∞` | Constants |

Precedence, from loosest: `:=`, `->`, `\|`, `=`/`>`, `+`/`-`, `*`/`/`/implicit multiplication, unary minus, `^`. So `-x^2` is `-(x^2)`.

If the tool can't parse a modified math string, repack stops with an error and writes nothing. Pass `--allow-fallback` to keep that region's original math instead (with a warning).

### Repack to `.mcdx`

```bash
python3 mcdx_converter.py repack output_directory/ output.mcdx
```

The resulting `output.mcdx` is a valid Mathcad Prime document. Repack compares each region with the unpacked `assets/mathcad/worksheet.xml`: regions you did not edit are copied over verbatim, and if nothing was edited the worksheet is kept byte-for-byte. Edited math keeps the identifier labels (variable/constant) of the original.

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
- **Text regions**: Plain text is extracted and editable; unedited text keeps its original XAML formatting.
- **Plot regions**: Preserved exactly via original XML (plot editing is not yet supported in YAML).
- **All other files** (settings, results, headers, footers, relationships): Copied unchanged from `assets/`.

## Limitations

- Only a subset of Mathcad's math constructs are supported for editable round-trip. Complex programming (if/for/while), units, 3D plots, and embedded Excel components are preserved but not editable in YAML.
- `result.xml` (cached calculation results) is preserved as-is. Mathcad Prime will recalculate the sheet if the cached results are stale.
- Editing a math region rebuilds it from the text notation. Some constructs come back as an equivalent but differently encoded expression (for example `2π` as an explicit multiplication); `tests/test_notation.py` lists the known gaps.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests use `5.57.mcdx` as a golden file: an unedited round trip must be byte-identical, an edit may only change the edited region, and every math region must survive MathML → text → MathML. Regions that don't yet are listed in `KNOWN_GAPS` in `tests/test_notation.py` as strict xfails, so fixing one forces its entry to be removed.

## Files

- `mcdx_converter.py` — Main CLI tool (unpack / repack)
- `math_notation.py` — Bidirectional MathML ↔ readable string converter
- `mcdx_utils.py` — ZIP/OPC and XML helpers
