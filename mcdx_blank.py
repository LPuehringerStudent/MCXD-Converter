"""A blank Mathcad Prime worksheet, built from scratch.

Prime's automation API can't create a worksheet, so the package is written
here: the parts Prime itself writes for an empty worksheet, with its default
settings (A4 portrait, SI units, 3 decimal places, Tahoma text). Prime opens
it, calculates it and fills in the rest (header, footer, layout) when it
saves. Files claim to come from Prime 11, which Prime 11 and 12 both open.
"""

import io
import zipfile
from typing import List, Tuple

CONTENT_TYPES = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="xml" ContentType="application/vnd.openxmlformats-officedocument.mathprocessingml.mathcad.main+xml" />'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml" />'
    '<Default Extension="XamlPackage" ContentType="application/zip" />'
    '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml" />'
    '<Override PartName="/docProps/app.xml" ContentType="application/mathcad.extended-properties+xml" />'
    '<Override PartName="/mathcad/settings/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.mathprocessingml.mathcad.settings.presentation+xml" />'
    '<Override PartName="/mathcad/settings/calculation.xml" ContentType="application/vnd.openxmlformats-officedocument.mathprocessingml.mathcad.settings.calculation+xml" />'
    '<Override PartName="/mathcad/result.xml" ContentType="application/vnd.openxmlformats-officedocument.mathprocessingml.mathcad.result+xml" />'
    '<Override PartName="/mathcad/integration.xml" ContentType="application/vnd.openxmlformats-officedocument.mathprocessingml.mathcad.integration+xml" />'
    '</Types>'
)

ROOT_RELS = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="/mathcad/worksheet.xml" Id="R0000000000000001" />'
    '<Relationship Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" '
    'Target="/docProps/core.xml" Id="R0000000000000002" />'
    '</Relationships>'
)

WORKSHEET_RELS = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships" />'
)

WORKSHEET = (
    '<worksheet msg-id="NoMessage" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
    'xmlns:ve="http://schemas.openxmlformats.org/markup-compatibility/2006" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:ws="http://schemas.mathsoft.com/worksheet50" xmlns:ml="http://schemas.mathsoft.com/math50" '
    'xmlns:u="http://schemas.mathsoft.com/units10" xmlns:p="http://schemas.mathsoft.com/provenance10" '
    'xmlns="http://schemas.mathsoft.com/worksheet50"><regions /></worksheet>'
)

CORE = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties">'
    '<cp:revision>1</cp:revision>'
    '</cp:coreProperties>'
)

APP = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<properties xmlns:xsd="http://www.w3.org/2001/XMLSchema" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
    'xmlns="http://schemas.mathsoft.com/extended-properties">'
    '<appVersion>11.0.0.0</appVersion>'
    '<serializationVersion architecture="x64" Culture="en-US" UiCulture="en-US">11.0.0.1</serializationVersion>'
    '<engineVersion>11.0.0.21</engineVersion><build>2025.03.10.001</build>'
    '<schemaPropertiesList>'
    '<schemaProperties name="App" version="1.3.4" />'
    '<schemaProperties name="Calculation" version="1.11.0" />'
    '<schemaProperties name="Integration" version="1.3.1" />'
    '<schemaProperties name="Math" version="5.10.9" />'
    '<schemaProperties name="Presentation" version="1.11.0" />'
    '<schemaProperties name="Provenance" version="1.3.1" />'
    '<schemaProperties name="Result" version="1.8.1" />'
    '<schemaProperties name="SimpleTypes" version="1.3.1" />'
    '<schemaProperties name="Units" version="12.3.1" />'
    '<schemaProperties name="Worksheet" version="5.10.7" />'
    '</schemaPropertiesList></properties>'
)

_MATH_FONT = "Ptc.Controls.Core;component/Fonts/#Mathcad UniMath Prime"


def _math_style(name: str, weight: str, style: str, color: str) -> str:
    return (f'<mathStyle name="{name}" font-family="{_MATH_FONT}" font-size="14.666666666666668" '
            f'font-weight="{weight}" font-style="{style}" color="{color}" font-stretch="Normal" />')


def _text_style(name: str, size: str, foreground: str = "#FF000000") -> str:
    return (f'<textStyle name="{name}" style-key="{name}" based-on-key="" font-family="Tahoma" '
            f'font-weight="Normal" font-size="{size}" font-style="Normal" background="#00FFFFFF" '
            f'foreground="{foreground}" marker-style="None" text-indent="0" text-align="Left" />')


def _layout_style(name: str, background: str) -> str:
    return (f'<textStyle name="{name}" font-family="Tahoma" font-size="11" font-weight="Normal" '
            f'font-style="Normal" variants="Normal" background="{background}" foreground="#FF000000" '
            f'margin="0,0,0,0" based-on-key="" style-key="{name}" marker-style="None" text-indent="0" '
            f'text-align="Left" />')


PRESENTATION = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<presentation xmlns:ws="http://schemas.mathsoft.com/worksheet50" '
    'xmlns="http://schemas.ptc.com/mathcad/settings/presentation10">'
    '<pageModel paper-code="A4" grid-size="Standard" orientation="Portrait" margin-type="Standard" />'
    '<mathRendering><mathStyles>'
    + _math_style("Variable", "Normal", "Italic", "#FF000000")
    + _math_style("Unit", "Bold", "Italic", "#FF00008B")
    + _math_style("Constant", "Bold", "Italic", "#FF556B2F")
    + _math_style("Function", "Normal", "Normal", "#FF000000")
    + _math_style("System", "Bold", "Normal", "#FF000000")
    + _math_style("Keyword", "Bold", "Normal", "#FF000000")
    + '</mathStyles>'
    '<formatting FontFamily="Mathcad UniMath Prime" FontSize="11" Bold="false" Italic="false" '
    'Underline="false" ForegroundColor="#FF000000" BackgroundColor="#00FFFFFF" />'
    '<ws:results>'
    '<general precision="3" show-trailing-zeros="false" radix="dec" zero-threshold="15" '
    'imaginary-value="i" exponential-threshold="3" complex-threshold="10" '
    'xmlns="http://schemas.mathsoft.com/worksheet50" />'
    '<matrix size="12,12" offset="0,0" show-indices="false" expand-nested-arrays="false" '
    'xmlns="http://schemas.mathsoft.com/worksheet50" />'
    '<ws:unit simplify-units="true" />'
    '</ws:results></mathRendering>'
    '<textRendering ProofingLanguage="en-us"><textStyles>'
    + _text_style("Heading 1", "21.3333333333333", "#FF2E3192")
    + _text_style("Heading 2", "17.3333333333333", "#FF2E3192")
    + _text_style("Heading 3", "16", "#FF2E3192")
    + _text_style("Normal", "14.666666666666668")
    + _text_style("Subtitle", "24")
    + _text_style("Title", "37.3333333333333")
    + _layout_style("areaLayoutStyle", "#FF8ED0DC")
    + _layout_style("headerLayoutStyle", "#00FFFFFF")
    + _layout_style("footerLayoutStyle", "#00FFFFFF")
    + '</textStyles></textRendering></presentation>'
)

CALCULATION = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<calculation cache-worksheet="true" xmlns="http://schemas.ptc.com/mathcad/settings/calculation10">'
    '<builtInVariables array-origin="0" convergence-tolerance="0.001" constraint-tolerance="0.001" '
    'prn-col-width="8" prn-precision="4" random-seed="1" />'
    '<calculationBehavior automatic-recalculation="true" strings-use-origin="false" '
    'matrix-strict-singularity-check="false" exact-boolean="true" units-in-symbolics="false" '
    'constants-in-symbolics="false" symbolic-engine="axiom" bin-oct-hex-mode="false" />'
    '<units><customUnitSystem base-unit-system="si"><baseUnits /><derivedUnits /></customUnitSystem>'
    '<currentUnitSystem name="si" /></units></calculation>'
)

RESULT = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<resultsList xmlns:ml="http://schemas.mathsoft.com/math50" xmlns:u="http://schemas.mathsoft.com/units10" '
    'xmlns="http://schemas.mathsoft.com/result10" />'
)

INTEGRATION = '<?xml version="1.0" encoding="utf-8"?><regions xmlns="http://schemas.ptc.com/integration10" />'

# (name, content, compressed) in the order Prime writes them.
PARTS: List[Tuple[str, str, bool]] = [
    ("mathcad/worksheet.xml", WORKSHEET, True),
    ("_rels/.rels", ROOT_RELS, False),
    ("mathcad/_rels/worksheet.xml.rels", WORKSHEET_RELS, True),
    ("[Content_Types].xml", CONTENT_TYPES, True),
    ("docProps/core.xml", CORE, True),
    ("docProps/app.xml", APP, True),
    ("mathcad/settings/presentation.xml", PRESENTATION, True),
    ("mathcad/settings/calculation.xml", CALCULATION, True),
    ("mathcad/result.xml", RESULT, True),
    ("mathcad/integration.xml", INTEGRATION, True),
]


def blank_package() -> bytes:
    """The bytes of an empty .mcdx worksheet."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, content, compressed in PARTS:
            z.writestr(name, content.encode("utf-8"),
                       compress_type=zipfile.ZIP_DEFLATED if compressed else zipfile.ZIP_STORED)
    return buf.getvalue()
