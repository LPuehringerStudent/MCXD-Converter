"""Calculated results stored in a .mcdx package.

Prime keeps the values it computed in ``mathcad/result.xml``: one
``resultData`` per math region, linked from the region's ``<math resultRef=...>``.
It holds the calculation status, the value of an ``=`` evaluation (as math
MathML) and engine errors with a readable message. Results are only as fresh
as the last time Prime calculated and saved the file; edited regions lose their
``resultRef`` until Prime recalculates them.
"""

import io
import os
import zipfile
from typing import Dict, NamedTuple, Optional, Union

from lxml import etree

from mcdx_utils import WS_NS
from math_notation import mathml_to_string

RESULT_NS = "http://schemas.mathsoft.com/result10"
ML_NS = "http://schemas.mathsoft.com/math50"


class RegionResult(NamedTuple):
    status: str            # "Synchronized" (calculated) or "Pending"
    value: Optional[str]   # the evaluated value in the text notation, if any
    error: Optional[str]   # Prime's error message, if the calculation failed


def _value(result: etree._Element) -> Optional[str]:
    if not len(result):
        return None
    try:
        return mathml_to_string(result[0])
    except Exception:  # noqa: BLE001 - an unknown construct still has text
        text = " ".join(t.strip() for t in result.itertext() if t.strip())
        return text or None


def _error(data: etree._Element) -> Optional[str]:
    messages = []
    for err in data.iter(f"{{{RESULT_NS}}}engineError"):
        code = err.findtext(f"{{{RESULT_NS}}}errorCode") or ""
        message = err.findtext(f"{{{RESULT_NS}}}resource-string") or code
        if "{0}" in message and "\t" in code:
            # error("text") in a program: the code is "user%_error<TAB>text"
            message = message.replace("{0}", code.split("\t", 1)[1])
        if message:
            messages.append(message.strip())
    return "; ".join(messages) or None


def results_by_region(source: Union[str, os.PathLike, bytes]) -> Dict[str, RegionResult]:
    """region-id -> RegionResult for every math region that has a stored result."""
    if isinstance(source, bytes):
        source = io.BytesIO(source)
    with zipfile.ZipFile(source) as z:
        names = set(z.namelist())
        if "mathcad/result.xml" not in names:
            return {}
        results = etree.fromstring(z.read("mathcad/result.xml"))
        worksheet = etree.fromstring(z.read("mathcad/worksheet.xml"))
    by_id = {d.get("result-id"): d for d in results.iter(f"{{{RESULT_NS}}}resultData")}
    found: Dict[str, RegionResult] = {}
    for region in worksheet.iter(f"{{{WS_NS}}}region"):
        math = region.find(f"{{{WS_NS}}}math")
        data = by_id.get(math.get("resultRef")) if math is not None else None
        if data is None:
            continue
        result = data.find(f"{{{ML_NS}}}result")
        found[region.get("region-id")] = RegionResult(
            data.get("calculation-status", ""),
            _value(result) if result is not None else None,
            _error(data))
    return found
