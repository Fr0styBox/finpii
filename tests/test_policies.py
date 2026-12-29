"""Check that the policy files are consistent. Whether a law has changed is checked by tools/check_sources.py."""
import re
from datetime import date

import pytest

from finpii import Policy

NAMES = {"개인정보 보호법": "개인정보 보호법", "신용정보법": "신용정보의 이용", "가상자산이용자보호법": "가상자산 이용자", "정보통신망법": "정보통신망",
         "전자상거래법": "전자상거래", "특정금융정보법": "특정 금융거래", "개인정보의 안전성": "개인정보의 안전성", "통관고유부호": "통관고유부호", "위치정보법": "위치정보의 보호",
         "개인정보 영향평가": "영향평가 수행안내서", "PDPA 2012": "Personal Data Protection Act", "PDPC Advisory Guidelines on Key": "Key Concepts",
         "PDPC Advisory Guidelines on NRIC": "NRIC", "UK GDPR": "UK GDPR", "Data Protection Act": "Data Protection Act", "WP248": "WP248",
         "CCPA": "California", "GLBA": "Safeguards", "HIPAA": "HIPAA", "NIST": "NIST", "IRS": "IRS"}


@pytest.mark.parametrize("country", ["kr", "sg", "uk", "us"])
def test_every_cited_law_is_listed_as_a_source(country):
    data = Policy.builtin(country).data
    titles = " / ".join(s["title"] for s in data["sources"])
    for name, spec in data["types"].items():
        for basis in spec["basis"]:
            key = next((k for k in NAMES if basis.startswith(k)), None)
            assert key and NAMES[key] in titles, (name, basis)


@pytest.mark.parametrize("country", ["kr", "sg", "uk", "us"])
def test_sources_can_be_checked_again(country):
    data = Policy.builtin(country).data
    date.fromisoformat(data["checked_on"])
    for s in data["sources"]:
        assert re.match(r"https://", s["url"])
    assert any("check" in s for s in data["sources"]) or country == "sg"
