"""End-to-end checks in a real Mathcad Prime under Wine.

Opt-in: run with ``MCDX_PRIME=1 python -m pytest -m prime``. Prime must be
installed (see prime_check.py for configuration); running is slow.
"""

import os

import pytest
import yaml

from conftest import SAMPLE, repack, unpack
from prime_check import check_in_prime, math_by_region, prime_available

pytestmark = [
    pytest.mark.prime,
    pytest.mark.skipif(
        os.environ.get("MCDX_PRIME") != "1" or not prime_available(),
        reason="set MCDX_PRIME=1 and install Mathcad Prime under Wine",
    ),
]


@pytest.fixture(scope="module")
def prime_original(tmp_path_factory):
    """Prime's own re-save of the untouched sample: the reference."""
    result = check_in_prime(SAMPLE, keep_dir=str(tmp_path_factory.mktemp("orig")))
    assert result.loaded, result.log
    return result


def test_sample_loads_in_prime(prime_original):
    assert prime_original.saved
    assert len(math_by_region(prime_original.resaved_path)) == len(math_by_region(SAMPLE))


def test_edited_worksheet_loads_and_keeps_other_math(prime_original, tmp_path):
    out_dir = tmp_path / "unpacked"
    assert unpack(SAMPLE, str(out_dir)) == 0
    with open(out_dir / "worksheet.yaml", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    edited = next(r for r in data["regions"] if r.get("math_string") == "N := [[33.18], [0]]")
    edited["math_string"] = "N := [[33.19], [0]]"
    with open(out_dir / "worksheet.yaml", "w", encoding="utf-8") as f:
        yaml.dump(data, f, allow_unicode=True, sort_keys=False)
    ours = tmp_path / "edited.mcdx"
    assert repack(str(out_dir), str(ours)) == 0

    result = check_in_prime(str(ours), keep_dir=str(tmp_path / "prime"))
    assert result.loaded and result.saved, result.log

    reference = math_by_region(prime_original.resaved_path)
    resaved = math_by_region(result.resaved_path)
    assert sorted(resaved) == sorted(reference)
    rid = str(edited["region_id"])
    for key in reference:
        if key != rid:
            assert resaved[key] == reference[key], f"Prime changed region {key}"
    assert b"33.19" in resaved[rid]


def test_broken_file_reports_not_loaded(tmp_path):
    """A worksheet Prime refuses must come back as loaded=False with a reason."""
    import zipfile
    broken = tmp_path / "broken.mcdx"
    with zipfile.ZipFile(SAMPLE) as src, zipfile.ZipFile(broken, "w") as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "mathcad/worksheet.xml":
                data = data[: len(data) // 2]  # truncated XML
            dst.writestr(info, data)
    result = check_in_prime(str(broken), keep_dir=str(tmp_path / "prime"))
    assert not result.loaded
    assert result.error
