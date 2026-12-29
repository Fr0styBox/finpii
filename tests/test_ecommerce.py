"""E-commerce documents. All values are made up."""
import pytest

from finpii import scan


def found(text, **kw):
    return {(e.type, e.text): e.status.value for e in scan(text, **kw).entities}


def test_korean_order_sheet():
    text = """주문번호: 20261227-0001234
받는 분: 이서준
연락처: 010-2345-6789
배송지: 서울특별시 마포구 월드컵북로 21, 502호
공동현관 비밀번호: #1234*
개인통관고유부호: P123456789012
운송장번호: 1234-5678-9012
환불계좌: 카카오뱅크 3333-01-1234567 예금주 이서준
결제 금액 35,000원"""
    r = scan(text)
    assert found(text) == {k: "confirmed" for k in [
        ("ORDER_NO", "20261227-0001234"), ("PERSON", "이서준"), ("PHONE", "010-2345-6789"), ("ADDRESS", "서울특별시 마포구 월드컵북로 21, 502호"),
        ("ACCESS_CODE", "#1234*"), ("CUSTOMS_ID", "P123456789012"), ("TRACKING_NO", "1234-5678-9012"), ("ACCOUNT", "3333-01-1234567")]}
    assert r.level == 1
    assert r.redact().endswith("예금주 [이름]\n결제 금액 35,000원")


def test_english_order_email():
    text = """Dear Priya Nair,
Order number: SG-88213
Ship to: Priya Nair
Blk 123 Ang Mo Kio Avenue 3 #05-678 Singapore 560123
Mobile: 9123 4567
Lobby code: 4821#
Tracking no: SPX1234567890
Total: S$48.90"""
    assert found(text, country="sg") == {k: "confirmed" for k in [
        ("PERSON", "Priya Nair"), ("ORDER_NO", "SG-88213"), ("ADDRESS", "Blk 123 Ang Mo Kio Avenue 3 #05-678 Singapore 560123"),
        ("PHONE", "9123 4567"), ("ACCESS_CODE", "4821#"), ("TRACKING_NO", "SPX1234567890")]}


@pytest.mark.parametrize("text", [
    "오늘 주문하시면 내일 도착합니다. 3만원 이상 무료배송",
    "상품코드 A-1029 재고 35개, 할인가 12,900원",
    "배송 문의는 1588-1234로 연락해 주세요",
    "리뷰 4.8점, 구매 1,204건",
    "교환 및 반품은 수령 후 7일 이내 가능합니다",
])
def test_shop_copy_is_not_personal(text):
    assert found(text) == {}


def test_customs_number_without_a_label_is_only_suspected():
    assert found("P123456789012") == {("CUSTOMS_ID", "P123456789012"): "suspected"}
