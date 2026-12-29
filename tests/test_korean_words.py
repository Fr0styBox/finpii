"""Ordinary words should not be taken for names or addresses, and names should still be found."""
import time

import pytest

from finpii import Scanner

SCANNER = Scanner("KR", thorough=True)


def found(text, kinds=("PERSON", "ADDRESS")):
    return [text[e.start:e.end] for e in SCANNER.scan(text).entities if e.type in kinds]


@pytest.mark.parametrize("text", [
    "변경된 내용은 아래와 같습니다.",
    "추가 서류가 필요한 경우 보고서를 내주세요.",
    "잠시만요, 요금제를 확인하겠습니다.",
    "서류를 스캔하여 보내주시면 됩니다.",
    "설정은 그대로이고 현상은 같습니다.",
    "이상이 없음을 확인했습니다.",
    "문의주시면 안내해 드리겠습니다.",
    "주치의 상담실로 오세요.",
    "거주지 변동이 감지되었습니다.",
])
def test_everyday_words_are_not_reported(text):
    assert found(text) == []


@pytest.mark.parametrize("text, name", [
    ("이정은 고객님께 안내드립니다.", "이정은"),
    ("김하은은 어제 가입했습니다.", "김하은"),
    ("담당자 남궁민수에게 연락하세요.", "남궁민수"),
    ("어제 이수진이 다녀갔습니다.", "이수진"),
    ("고객 총호옥 님이 신청했습니다.", "총호옥"),
])
def test_names_survive_the_word_check(text, name):
    assert name in found(text)


@pytest.mark.parametrize("seed", ["하", "이정은 ", "하여", "음은", "가나다라"])
def test_long_korean_input_is_fast(seed):
    began = time.process_time()
    SCANNER.scan((seed * 40_000)[:40_000])
    assert time.process_time() - began < 5
