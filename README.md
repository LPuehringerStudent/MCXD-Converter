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

You can modify `math_string` directly. Supported notation includes:

| Notation | Meaning |
|----------|---------|
| `f(x) := expr` | Function definition |
| `H := [[a], [b]]` | Matrix definition |
| `W[i] := expr` | Indexed variable definition |
| `expr -> result` | Symbolic evaluation |
| `expr \| solve x -> result` | Symbolic evaluation with command |
| `derivative(f(x), x)` | First derivative |
| `derivative(f(x), x, 2)` | Higher-order derivative |
| `integral(f(x), x, a, b)` | Definite integral |
| `limit(f(x), x, inf)` | Limit |
| `sqrt(x)`, `nthroot(n, x)` | Roots |
| `v(2)` | Numeric evaluation |
| `pi`, `e`, `inf`, `∞` | Constants |

If the tool can't parse your modified math string, it will fall back to the preserved `original_xml` and print a warning.

### Repack to `.mcdx`

```bash
python3 mcdx_converter.py repack output_directory/ output.mcdx
```

The resulting `output.mcdx` is a valid Mathcad Prime document.

## Example

```bash
# Unpack
python3 mcdx_converter.py unpack my_sheet.mcdx my_sheet_edit/

# Edit my_sheet_edit/worksheet.yaml in your favorite editor...

# Repack
python3 mcdx_converter.py repack my_sheet_edit/ my_sheet_modified.mcdx
```

## What is preserved

- **Math regions**: Converted to editable strings; original XML is kept as fallback.
- **Text regions**: Plain text is extracted and editable; original XAML formatting is preserved as fallback.
- **Plot regions**: Preserved exactly via original XML (plot editing is not yet supported in YAML).
- **All other files** (settings, results, headers, footers, relationships): Copied unchanged from `assets/`.

## Limitations

- Only a subset of Mathcad's math constructs are supported for editable round-trip. Complex programming (if/for/while), units, 3D plots, and embedded Excel components are preserved but not editable in YAML.
- `result.xml` (cached calculation results) is preserved as-is. Mathcad Prime will recalculate the sheet if the cached results are stale.
- Attribute ordering and XML indentation may differ from the original file, but the structural content is preserved.

## Files

- `mcdx_converter.py` — Main CLI tool (unpack / repack)
- `math_notation.py` — Bidirectional MathML ↔ readable string converter
- `mcdx_utils.py` — ZIP/OPC and XML helpers
