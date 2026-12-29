"""Gender, education, family, body, hobbies, beliefs, location, biometrics and cookies in the level table."""
import time

import pytest

from finpii import Scanner, scan

WHO = "신청인 김서윤(010-1234-5678) "
NEW = {"LOCATION", "BIOMETRIC", "GENDER", "EDUCATION", "BODY", "FAMILY", "HOBBY", "WEB_TRACE", "SENSITIVE", "HEALTH"}


def found(text, **options):
    return [(e.type, e.text, e.status.value) for e in scan(text, **options).entities if e.type in NEW]


FACTS = [
    ("현재 위치: 서울 강남구 역삼동 인근", "LOCATION", "서울 강남구 역삼동 인근", 1),
    ("GPS 좌표 37.498095, 127.027610", "LOCATION", "37.498095, 127.027610", 1),
    ("지문 템플릿: A9f3c2E1b7d8099aFFe1", "BIOMETRIC", "A9f3c2E1b7d8099aFFe1", 1),
    ("종교: 기독교", "SENSITIVE", "기독교", 1),
    ("지지정당: 무소속", "SENSITIVE", "무소속", 1),
    ("성적 지향: 동성애", "SENSITIVE", "동성애", 1),
    ("유전자 검사 결과 BRCA1 변이 보유", "SENSITIVE", "유전자 검사 결과 BRCA1 변이", 1),
    ("벌금 300만원 선고", "SENSITIVE", "벌금 300만원 선고", 1),
    ("지체장애 3급", "HEALTH", "지체장애 3급", 1),
    ("성별: 여", "GENDER", "여", 2),
    ("만 45세 남성", "GENDER", "남성", 2),
    ("최종학력: 한국대학교 경영학과 졸업", "EDUCATION", "한국대학교 경영학과 졸업", 2),
    ("혼인상태: 이혼", "FAMILY", "이혼", 2),
    ("부양가족 수: 3명", "FAMILY", "3명", 2),
    ("키는 162센티입니다", "BODY", "162센티", 2),
    ("체중 68kg", "BODY", "68kg", 2),
    ("취미: 등산, 낚시", "HOBBY", "등산, 낚시", 2),
    ("JSESSIONID=8F3A9C1D22E4B7", "WEB_TRACE", "JSESSIONID=8F3A9C1D22E4B7", 3),
    ("방문 페이지: https://shop.example.com/cart?id=3", "WEB_TRACE", "https://shop.example.com/cart?id=3", 3),
]


@pytest.mark.parametrize("text,kind,value,level", FACTS)
def test_a_fact_about_an_identified_person_is_confirmed(text, kind, value, level):
    e = next(e for e in scan(WHO + text).entities if e.type == kind)
    assert (e.text, e.status.value, e.level) == (value, "confirmed", level)


@pytest.mark.parametrize("text,kind,value,level", FACTS)
def test_the_same_fact_without_a_person_is_never_confirmed(text, kind, value, level):
    assert all(status == "suspected" for _, _, status in found(text))


@pytest.mark.parametrize("text", [
    "학력 무관, 성별 무관", "키 160cm 이상 우대", "자녀 2명 이상 가구 대상", "미혼 청년 대상 전세대출", "여성 고객 대상 이벤트",
    "남성 고객 비율은 45%입니다", "장애인 할인 혜택", "시각장애인을 위한 점자 안내", "지문 인식 기능을 지원합니다", "쿠키 설정을 변경할 수 있습니다",
    "현재 위치 기반 서비스 이용약관", "종교 단체 기부금 공제", "취미 활동 지원비", "택배 무게는 20kg 이하만 접수합니다", "상품 크기 150cm x 200cm",
    "민주당 의원이 발의한 법안", "학력 조회 동의서", "암호 키 128비트", "키 값 128을 입력하세요", "이혼, 상속 상담", "메모하고 다녀야 합니다",
    "해병대 출신 모임", "검사 결과 나왔습니다", "현재 위치: 홈 > 고객센터 > 공지사항", "취미: 선택 입력 항목입니다",
    "시각장애 체험 행사", "유전자 검사 서비스 음성 안내", "수집 항목: 이름, 성별, 학력, 결혼여부, 취미, 종교, 키, 몸무게", "종교: 선택",
    "징역 5년 이하 또는 벌금 5천만원 이하", "쿠키: 이용자 컴퓨터에 저장되는 작은 파일", "한국대학교 병원 주차 안내", "보수: 월 300만원", "성범죄경력 조회 동의서"])
def test_general_wording_is_left_alone(text):
    assert found(WHO + text) == []


def test_weak_candidates_only_appear_in_thorough_mode_and_stay_suspected():
    text = WHO + "저는 172cm인데 60kg이고 한양대 다녀요. 무교예요."
    assert ("BODY", "172cm", "suspected") not in found(text)
    more = found(text, thorough=True)
    assert ("BODY", "172cm", "suspected") in more and ("BODY", "60kg", "suspected") in more


def test_table_columns():
    text = "이름,성별,최종학력,결혼여부,키,종교\n김서윤,여,대졸,기혼,162,불교\n박도현,남,고졸,미혼,178,무교"
    got = found(text)
    assert [g[0] for g in got] == ["GENDER", "EDUCATION", "FAMILY", "BODY", "SENSITIVE"] * 2
    assert {g[2] for g in got} == {"confirmed"}


def test_coordinates_of_branches_are_not_confirmed():
    got = found("지점명\t위도\t경도\n강남점\t37.498095\t127.027610")
    assert got and {g[2] for g in got} == {"suspected"}


def test_other_countries_do_not_use_these_types():
    assert not NEW - {"HEALTH", "SENSITIVE"} & set(Scanner("uk").policy.types)


@pytest.mark.parametrize("piece", ["대학교 ", "가나다학과 ", "현재 위치 가 ", "취미: 가,", "Cookie: a1; ", "유전자 검사 결과 ", "키 1", "교회"])
def test_long_repetitive_input_stays_fast(piece):
    scanner = Scanner("kr", thorough=True)
    scanner.scan("준비")
    began = time.process_time()
    scanner.scan((piece * 50_000)[:100_000])
    assert time.process_time() - began < 5
