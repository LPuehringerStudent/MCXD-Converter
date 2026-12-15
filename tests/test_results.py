"""Tests for reading calculated results (mathcad/result.xml) of a package."""

import zipfile

from conftest import SAMPLE
from mcdx_results import RegionResult, results_by_region

R10 = "http://schemas.mathsoft.com/result10"


def _with_result_xml(tmp_path, change) -> str:
    """Copy of the sample with ``change(text)`` applied to mathcad/result.xml."""
    out = tmp_path / "results.mcdx"
    with zipfile.ZipFile(SAMPLE) as src, zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "mathcad/result.xml":
                data = change(data.decode("utf-8-sig")).encode("utf-8")
            dst.writestr(info, data)
    return str(out)


def test_values_of_evaluations():
    results = results_by_region(SAMPLE)
    assert results["16"] == RegionResult("Synchronized", "[[0], [0.3989422804014327]]", None)
    assert results["19"].value == "[[1], [0.24197072451914337]]"


def test_definitions_have_status_but_no_value():
    results = results_by_region(SAMPLE)
    assert results["11"] == RegionResult("Synchronized", None, None)
    assert "0" not in results  # text region: no result


def test_accepts_bytes():
    with open(SAMPLE, "rb") as f:
        assert results_by_region(f.read())["16"].value == "[[0], [0.3989422804014327]]"


def test_engine_error_message(tmp_path):
    error = ('<engineErrors><engineError error-id="0" error-node-handle="2"><errorCode>bad%_variable</errorCode>'
             '<errorArgument>0</errorArgument><resource-string>This variable is undefined.</resource-string>'
             '</engineError></engineErrors>')

    def change(text):
        start = text.index('result-id="9"')
        end = text.index("</resultData>", start)
        head = text[:start] + 'result-id="9" calculation-status="Synchronized">'
        return head + error + text[end:]

    result = results_by_region(_with_result_xml(tmp_path, change))["16"]
    assert result == RegionResult("Synchronized", None, "This variable is undefined.")


def test_pending_status(tmp_path):
    path = _with_result_xml(tmp_path, lambda t: t.replace(
        'result-id="9" calculation-status="Synchronized"', 'result-id="9" calculation-status="Pending"'))
    assert results_by_region(path)["16"].status == "Pending"


def test_package_without_results(tmp_path):
    out = tmp_path / "nores.mcdx"
    with zipfile.ZipFile(SAMPLE) as src, zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            if info.filename != "mathcad/result.xml":
                dst.writestr(info, src.read(info.filename))
    assert results_by_region(str(out)) == {}


def _replace_result_9(tmp_path, inner):
    def change(text):
        start = text.index('result-id="9"')
        end = text.index("</resultData>", start)
        return text[:start] + 'result-id="9" calculation-status="Synchronized">' + inner + text[end:]
    return results_by_region(_with_result_xml(tmp_path, change))["16"]


def test_value_with_units(tmp_path):
    inner = ('<ml:result><ml:unitedValue><ml:real>4.2</ml:real><u:unitMonomial>'
             '<u:unitReference power-denominator="1" power-numerator="1" unit="meter" />'
             '<u:unitReference power-denominator="1" power-numerator="-2" unit="second" />'
             '</u:unitMonomial></ml:unitedValue></ml:result>')
    assert _replace_result_9(tmp_path, inner).value == "4.2 m/s^2"


def test_derived_unit_names(tmp_path):
    inner = ('<ml:result><ml:unitedValue><ml:real>29.4</ml:real><u:unitMonomial>'
             '<u:unitReference power-denominator="1" power-numerator="1" unit="newton" />'
             '</u:unitMonomial></ml:unitedValue></ml:result>')
    assert _replace_result_9(tmp_path, inner).value == "29.4 N"


def test_user_error_message(tmp_path):
    """error("negative") in a program: Prime stores the text in the error code."""
    inner = ('<engineErrors><engineError error-id="0" error-node-handle="3" previous-error-id="-1">'
             '<errorCode>user%_error\tnegative</errorCode><errorArgument>4294967295</errorArgument>'
             '<resource-string>{0}</resource-string></engineError></engineErrors>')
    assert _replace_result_9(tmp_path, inner).error == "negative"
