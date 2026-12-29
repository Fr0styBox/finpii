"""Overdue debt written in words, and product conditions that sit near a customer's name. All names and numbers are made up."""
import time

import pytest

from finpii import scan


def masked(text, country="kr"):
    default, thorough = (scan(text, country=country, thorough=t).redact() for t in (False, True))
    assert default == thorough
    return default


@pytest.mark.parametrize("fact, value", [
    ("두 달 연체했습니다.", "두 달 연체"),
    ("2개월 연체했습니다.", "2개월 연체"),
    ("석 달째 연체 중입니다.", "석 달째 연체"),
    ("보름 연체했습니다.", "보름 연체"),
    ("최근3개월 연체했습니다.", "3개월 연체"),
    ("60일 이상 연체했습니다.", "60일 이상 연체"),
    ("2회연체 이력이 있습니다.", "2회연체"),
    ("넉 달 동안 이자를 연체했습니다.", "넉 달 동안 이자를 연체"),
    ("연체한 지 두 달 됐습니다.", "연체한 지 두 달"),
    ("연체 기간은 두 달입니다.", "연체 기간은 두 달"),
    ("연체 중입니다.", "연체 중"),
    ("연체 중이며 상환 의지가 없음.", "연체 중"),
    ("연체 중임을 확인함.", "연체 중"),
    ("연체했습니다.", "연체"),
    ("대출금 연체가 발생했습니다.", "연체"),
    ("연체 이력이 있습니다.", "연체 이력"),
    ("연체자로 등록되었습니다.", "연체자"),
])
def test_overdue_debt_of_a_named_person(fact, value):
    found = [(e.text, e.level) for e in scan("고객 박서연 님은 " + fact).confirmed if e.type == "DELINQUENCY"]
    assert found == [(value, 1)]


@pytest.mark.parametrize("fact", ["연체 이력이 없습니다.", "연체 중이 아닙니다.", "연체한 적이 없습니다.", "연체했던 적이 없습니다.", "무연체 상태입니다.",
                                  "연체 여부를 문의했습니다.", "연체 시 불이익을 문의했습니다.", "연체하면 어떻게 되는지 문의했습니다.", "연체 중단을 요청했습니다."])
def test_not_overdue(fact):
    assert masked("고객 박서연 님은 " + fact) == "고객 [이름] 님은 " + fact


@pytest.mark.parametrize("text", ["연체 중인 고객은 신청할 수 없습니다.", "두 달 연체하면 신용점수가 내려갑니다.", "2개월 연체 시 신용점수가 하락합니다.", "연체 중입니다."])
def test_overdue_debt_of_nobody(text):
    assert masked(text) == text


def test_general_rules_near_a_customer():
    rules = "\n연체 중인 고객은 신청할 수 없습니다.\n두 달 연체하면 신용점수가 내려갑니다."
    assert masked("고객 박서연 상담." + rules) == "고객 [이름] 상담." + rules


def test_product_condition_near_a_customer():
    terms = " 이 상품은 신용점수 700점 이상 고객 대상 대출 상품입니다."
    assert masked("고객 박서연의 신용점수 742점." + terms) == "고객 [이름]의 신용점수 [신용평점·등급]." + terms


@pytest.mark.parametrize("text, value", [
    ("고객 박서연의 신용점수는 700점 이상입니다.", "700점"),
    ("고객: 박서연\n신용점수: 700점 이상", "700점"),
    ("고객 박서연은 신용점수 700점 이상 고객 대상 상품을 신청함.", "700점"),
    ("고객 박서연의 대출 잔액 500만원. 대출 한도는 최대 3,000만원입니다.", "3,000만원"),
])
def test_unclear_condition_stays_suspected(text, value):
    assert value in [e.text for e in scan(text).suspected]


@pytest.mark.parametrize("text", [
    "해당 상품은 신용점수 700점 이상 고객 대상이며 한도는 최대 3,000만원임을 설명함.",
    "고객 대상이고 한도가 있음.", "고객 대상임을 설명함.", "고객 요청이며 처리함.", "고객 불만이며 접수함.", "신청인 동일임."])
def test_ordinary_word_with_is(text):
    assert masked(text) == text


@pytest.mark.parametrize("text, name", [("임차인의 성명은 조찬이며 본인", "조찬"), ("성함은 부대우이고 퇴사 예정", "부대우"), ("성명: 대상임", "대상임"),
                                        ("고객 이정임 상담", "이정임"), ("고객 김순임이며 본인 확인", "김순임")])
def test_real_names_stay(text, name):
    assert name in [e.text for e in scan(text).entities if e.type == "PERSON"]


@pytest.mark.parametrize("country", ["uk", "us", "sg"])
@pytest.mark.parametrize("text, value", [
    ("Customer Oliver Bennett is two months in arrears on his mortgage.", "two months in arrears"),
    ("Customer Oliver Bennett is 2 months in arrears on his mortgage.", "2 months in arrears"),
    ("Customer Oliver Bennett is in arrears.", "in arrears"),
    ("The customer is currently in arrears.", "in arrears"),
    ("Anna Smith is two months past due on her loan.", "two months past due"),
    ("Anna Smith is a month behind on her rent.", "a month behind"),
    ("I have fallen behind on my mortgage payments.", "behind on my mortgage payments"),
    ("She missed two payments.", "missed two payments"),
])
def test_arrears_in_words(country, text, value):
    assert [e.text for e in scan(text, country=country).entities if e.type == "DELINQUENCY"] == [value]


@pytest.mark.parametrize("text", [
    "If you are in arrears, contact us.", "If the customer is in arrears, charge a fee.", "Customers who are in arrears may be charged.", "The Rent Account is in arrears.",
    "Interest is paid monthly in arrears.", "I am not in arrears in the payment of any fees.", "If you missed a payment, call us.", "The report was two weeks late.",
    "We are two weeks behind schedule.", "Is the customer in arrears?"])
def test_general_arrears(text):
    assert masked(text, "uk") == text


def test_long_text_stays_fast():
    start = time.perf_counter()
    for text in ("고객 박서연 연체 중 " * 4000, "연체" * 10000, "두 달 " * 10000, "신용점수 700점 이상 고객 " * 4000):
        scan(text)
    for text in ("Oliver Bennett is in arrears " * 3000, "a few " * 10000, "is now " * 10000):
        scan(text, country="uk")
    assert time.perf_counter() - start < 20


@pytest.mark.parametrize("country,text,amount", [
    ("sg", "Customer: Tan Wei Ming, NRIC S1234567D. Annual income S$84,000, single.", "S$84,000"),
    ("us", "Client name: John Carter, SSN 219-09-9999. Annual income $84,000, single.", "$84,000"),
    ("uk", "Customer name: Emily Clarke. Annual salary £5, paid weekly.", "£5"),
    ("us", "Client name: John Carter, SSN 219-09-9999. Annual income $1,250,000.50, single.", "$1,250,000.50"),
    ("kr", "고객 박서연, 연봉 ₩84,000,000, 미혼", "₩84,000,000"),
])
def test_amount_stops_before_the_comma_after_it(country, text, amount):
    assert amount in [e.text for e in scan(text, country=country).entities]
