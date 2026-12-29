"""Telling what a cell holds from its column title, and thorough mode."""
import pytest

from finpii import scan


def found(text, **options):
    return {(e.type, e.text) for e in scan(text, **options).confirmed}


def test_csv_with_quotes_and_unlabelled_values():
    text = '고객명,메모,연락처,사번\n려현영,"가, 나",010-1234-5678,A1234\n"뢰예태",,,B5678\n\n다음 문장, 이름'
    assert found(text) == {("PERSON", "려현영"), ("PHONE", "010-1234-5678"), ("EMPLOYEE_ID", "A1234"), ("PERSON", "뢰예태"), ("EMPLOYEE_ID", "B5678")}


def test_markdown_table():
    text = "| Name | SSN | City |\n|---|---|---|\n| Ingo Brand | 219-09-9999 | Austin |"
    assert found(text, country="us") == {("PERSON", "Ingo Brand"), ("SSN", "219-09-9999")}


def test_form_with_title_next_to_value():
    assert found("성명\t뢰예태\n연락처\t010-1234-5678\n지점명\t강남점") == {("PERSON", "뢰예태"), ("PHONE", "010-1234-5678")}


@pytest.mark.parametrize("text", ["이름, 주소, 연락처를 적어 주세요.\n감사합니다, 또 뵙겠습니다, 안녕히", "상품명\t가격\n노트북\t1000", "이름,연락처\n,\n"])
def test_ordinary_text_is_not_a_table(text):
    assert not found(text)


def test_thorough_only_adds_suspected_items():
    text = "보고서 검토는 려다빈이 맡고 자료는 작산길 사무실로 보냅니다. 참조 A1234567"
    plain, more = scan(text), scan(text, thorough=True)
    assert plain.confirmed == more.confirmed == []
    assert {e.text for e in more.suspected} >= {"려다빈", "작산길", "A1234567"}
    assert len(more.suspected) > len(plain.suspected)


@pytest.mark.parametrize("text, kind, value", [
    ("환자명: 십지빈", "PERSON", "십지빈"), ("건강보험증 번호 12345678901", "HEALTH_ID", "12345678901"),
    ("운전면허번호 11-23-456789-01", "DRIVER_LICENSE", "11-23-456789-01"), ("생년은 1995년 3월 22일", "BIRTH_DATE", "1995년 3월 22일"),
    ("접속 주소 2001:db8:85a3:8d3:1319:8a2e:370:7348", "IP", "2001:db8:85a3:8d3:1319:8a2e:370:7348"),
])
def test_items_that_used_to_be_missed(text, kind, value):
    assert (kind, value) in found(text)


@pytest.mark.parametrize("text", ["인계자: 미정", "담당자: 없음", "문의자:\n", "시각 12:30:45", "std::vector 사용"])
def test_labels_and_blanks_are_not_names(text):
    assert not scan(text).entities


@pytest.mark.parametrize("country, text, address", [
    ("kr", "주소는 강원도 춘천시 당간지주길 71-7(근화동)입니다", "강원도 춘천시 당간지주길 71-7(근화동)"),
    ("us", "Address: 45 Park Lane, London, UK\nNext", "45 Park Lane, London, UK"),
    ("us", "Address: 45 Park Lane, 010 is next", "45 Park Lane"),
])
def test_address_is_masked_to_its_end(country, text, address):
    assert address in [e.text for e in scan(text, country=country).entities if e.type == "ADDRESS"]
