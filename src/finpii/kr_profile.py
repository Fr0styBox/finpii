"""Personal details in the Korean level table: gender, education, family, body, hobbies, beliefs, disability, location, biometrics, access traces.

The values are all ordinary words, so their shape says nothing. Only phrases that show what or whose the value is are read,
such as '학력: 대졸' or '키 175cm', and a person must be identified nearby to confirm one. Conditions such as '학력 무관' are dropped.
"""
from __future__ import annotations

import re

from .korean import ordinary
from .rules import Check, Context, Rule

_CONDITION_AFTER = re.compile(r"\s?(?:\S{0,3}\s)?(?:이상|이하|미만|초과|무관|우대|대상|가구|제한|가능자|한정|전용|여부|구분|선택|기준|관련|별(?![가-힣])|할인|혜택|지원|모집|코너|용(?![가-힣])|의\s?(?:경우|날)|(?:을|를)\s?위한|(?:이|나|을|를|은|는|도)?\s?(?:안\s?)?(?:넘|빠[지져졌진]|빼|감량|늘|줄[었어여])|체험|행사|인식\s?개선|이해\s?교육|보조|편의|단체|협회|복지관|학교|시설)")
_BLANK = re.compile(r"(?:선택|필수|입력|기재|작성|미입력|미기재|해당|확인|홈(?![가-힣])|메인|HOME)|[^\n]*고객\s?센터", re.I)  # hints in blank forms and site menu paths
_CONDITION_BEFORE = re.compile(r"(?:최소|최대|평균|예시|예:|기준|또는|혹은)[^\n.]{0,6}$")


def _about_person(reason: str, alone: bool = True) -> Check:
    """If alone is false, report only when a person is identified nearby."""
    def check(m: re.Match, c: Context):
        if _BLANK.match(c.text[c.start:c.end]) or _CONDITION_AFTER.match(c.after(12)) or _CONDITION_BEFORE.search(c.text[max(0, m.start() - 12):m.start()]):
            return None
        if c.near_identity():
            return True, f"{reason}, 가까이에 개인을 식별하는 정보가 있음"
        return (False, f"{reason}, 누구의 정보인지 불분명") if alone else None
    return check


def _weak(reason: str) -> Check:
    """For thorough mode. Never confirmed, even with a person nearby."""
    about = _about_person(reason)
    return lambda m, c: (False, reason) if about(m, c) else None


_UNITS = re.compile(r"(?:[군부소중대연]대|해병대|수색대|기동대|공수대|군악대|소방대|특공대|경비대|수비대|무대|침대|상대|시대|세대|절대|기대|반대|최대|확대|초대)$")


def _short_school(m: re.Match, c: Context):
    """Shortened school names, as in '경북대 졸업' or '휘문고 출신'. '메모하고 다녀' and '해병대 출신' are dropped."""
    name = m.group("s")
    if _UNITS.search(name) and name not in ("연대", "부산대") or name[-1] in "고중초" and name[-2] != "여" and ordinary(name):
        return None
    return _about_person("학교와 학적")(m, c)


def _rules(kind: str, reason: str, *patterns: str, alone: bool = True) -> list[Rule]:
    return [Rule(kind, re.compile(p, re.I), _about_person(reason, alone), 41, needs_identity=True) for p in patterns]


_IS = r"\s?(?:은|는|이|가)?\s?[:：|]?\s{0,3}"          # between a label and its value
_LABEL = r"\s{0,2}[:：|]\s{0,3}"                       # when a separator is required between a label and its value
_END = r"(?=(?:입니다|이에요|예요|이며|이고|이라|인데|임|으로|로|이|가|은|는|을|를|의|에|도|야|이야|요|이요)?(?:[\s,.·/)|;?!]|$))"
_L = r"(?<![가-힣])"

RELIGION = r"(?:기독교|개신교|천주교|가톨릭교?|카톨릭교?|불교|원불교|이슬람교?|힌두교|유대교|유교|무교|무종교|여호와의\s?증인|통일교|천도교|대종교|정교회|무슬림|신천지|조계종)"
_DISABILITY = r"(?:지체|시각|청각|언어|지적|정신|자폐성?|발달|뇌병변|신장|심장|호흡기|간|안면|장루[·ㆍ]?\s?요루|뇌전증)\s?장애"
_SCHOOL = r"[가-힣A-Za-z]{2,12}(?:대학교|대학원|(?:여자|과학|외국어|예술|체육|국제|공업|상업|정보)?고등학교|중학교|초등학교|전문대학?|사이버대학?)"
_SHORT_SCHOOL = r"[가-힣]{2,5}(?:여대|대|여고|고|여중|중|초)"
_MAJOR = r"[가-힣]{2,12}(?:학과|학부|공학과|교육과|전공)"
_ENROLLED = r"(?:졸업|재학|휴학|중퇴|수료|자퇴|입학|편입|출신|학사|석사|박사|나왔|나온|다니|다녔|다녀)"
_DEGREE = r"(?:무학|초졸|중졸|고졸|초대졸|전문대졸|대졸|대학원졸|(?:초등학교|중학교|고등학교|전문대학?|대학교?|대학원)\s?(?:졸업|재학|중퇴|수료|휴학)(?:\s?중)?|(?:전문)?학사|석사|박사)"
_MARRIED = r"(?:기혼|미혼|이혼|사별|별거|재혼|사실혼|비혼|독신)"
_CM = r"\s?(?:cm|㎝|센티(?:미터)?|센치(?:미터)?)"
_KG = r"\s?(?:kg|㎏|킬로(?:그램)?|키로(?:그램)?)"
_HEIGHT = r"(?:1[0-9]\d|2[01]\d|[5-9]\d)(?:\.\d)?"
_WEIGHT = r"(?:1\d\d|[1-9]\d)(?:\.\d)?"

RULES: tuple[Rule, ...] = (
    # Level 1: location, biometrics, sensitive data
    *_rules("LOCATION", "좌표",
            rf"(?:위도|latitude|\blat\b)\s?[:=]?\s{{0,2}}(?P<v>-?\d{{1,2}}\.\d{{2,10}}[^\d\n]{{1,16}}\d{{1,3}}\.\d{{2,10}})",
            r"(?<![\d.])(?P<v>3[3-8]\.\d{4,10}\s?[,/]\s?1(?:2[4-9]|3[0-2])\.\d{4,10})(?![\d.])"),
    *_rules("LOCATION", "위치 항목의 값",
            r"(?:현재\s?위치|실시간\s?위치|최종\s?위치|마지막\s?위치|최근\s?위치|접속\s?위치|단말기?\s?위치|차량\s?위치|위치\s?조회\s?결과|위치\s?추적\s?결과|GPS\s?(?:위치|기록)|기지국\s?위치|이동\s?경로)"
            r"\s?(?:은|는|가|이)?" r"(?:\s{0,2}[:：|]\s{0,3}|\s)(?P<v>[가-힣A-Za-z\d][가-힣A-Za-z\d ()\-→~>]{1,30}(?:역|동|구|시|군|읍|면|(?<!으)로|길|점|IC|JC|터미널|공항|병원|센터|빌딩|아파트|인근|부근|근처))" + _END),
    *_rules("BIOMETRIC", "생체인식정보 값",
            r"(?:지문|얼굴|안면|홍채|정맥|음성|성문|생체|손바닥)\s?(?:인식|특징)?\s?(?:정보|데이터|템플릿|특징값|특징점|해시|값|ID|코드)\s?[:=]\s?(?P<v>(?=[A-Za-z+/=_-]{0,60}\d)[A-Za-z\d+/=_-]{12,512})"),
    *_rules("BIOMETRIC", "생체인식정보 등록 사실",
            r"(?P<v>(?:지문|안면|얼굴|홍채|정맥|성문|생체)\s?(?:인식|인증)?\s?(?:정보|사진)?(?:을|를|이|가)?\s?(?:등록|채취|제출|수집|저장)\s?(?:완료|됨|함|했|하였|하셨|되었|됐|되어|일시|일자))", alone=False),
    *_rules("SENSITIVE", "종교 항목의 값", rf"{_L}(?:종교|신앙){_IS}(?P<v>{RELIGION}|교회|성당|절|없음)" + _END),
    *_rules("SENSITIVE", "종교를 드러내는 표현",
            rf"{_L}(?P<v>{RELIGION}(?:\s?(?:신자|신도|교인|집안|세례)|인(?=(?:이|입|은|데|라|\s|[,.])))?)(?=(?:을|를|만)?\s?(?:믿|신자|신도|집안|다니|개종)|(?:이고|이라|이에요|예요|입니다|이신|인데|이야|야|였|이었|거든|인\s?거|셔|세요)|[.,]|$)"),
    *_rules("SENSITIVE", "종교를 드러내는 표현", rf"{_L}(?P<v>(?:[가-힣]{{2,8}})?(?:교회|성당)|절)(?:를|을|에)?\s?(?:안\s?|못\s?)?(?:다니|다닌|다녀|다녔)"),
    *_rules("SENSITIVE", "정치적 견해 항목의 값",
            rf"(?:정치\s?(?:적)?\s?(?:성향|견해)|지지\s?정당|당적){_IS}(?P<v>진보|보수|중도(?:\s?(?:진보|보수))?|무당층|무소속|[가-힣]{{1,8}}당)" + _END,
            r"(?P<v>[가-힣]{2,8}당\s?(?:당원|지지자|권리당원|책임당원))"),
    *_rules("SENSITIVE", "인종·민족 정보",
            rf"{_L}(?:인종|민족){_LABEL}(?P<v>[가-힣]{{2,8}})" + _END, ),
    *_rules("SENSITIVE", "인종·민족 정보", rf"{_L}(?P<v>조선족|고려인|재중\s?동포|한족|흑인|백인|혼혈(?:인)?)" + _END, alone=False),
    *_rules("SENSITIVE", "성적 지향 정보",
            rf"(?:성적\s?(?:지향|취향)|성\s?정체성){_IS}(?P<v>[가-힣]{{2,8}})" + _END),
    *_rules("SENSITIVE", "성적 지향 정보", rf"{_L}(?P<v>동성애자?|양성애자?|무성애자?|트랜스젠더|성소수자|레즈비언|성전환\s?수술)" + _END, alone=False),
    *_rules("SENSITIVE", "유전자 검사정보",
            r"(?P<v>(?:유전자|DNA|유전체)\s?(?:검사|분석)(?!\s?(?:서비스|기관|업체|방법|안내))\s?(?:결과|소견)?(?:은|는|상|에서|:)?\s?[^\n.,]{0,20}?(?:양성|음성|변이|보인자|일치|불일치|보유))",
            r"(?P<v>(?:BRCA[12]|APOE(?:\s?[εe]?4)?|HLA-[A-Z\d*:]{1,12}|EGFR|KRAS|ALDH2)\s?(?:유전자)?\s?(?:돌연변이|변이|양성|음성|보인자|보유))"),
    *_rules("SENSITIVE", "범죄경력 정보",
            r"(?P<v>(?:징역|금고|벌금형?|집행유예)\s?(?:\d{1,3}\s?(?:년|개월|월|만\s?원|억\s?원)\s?)(?:\d{1,2}\s?개?월)?(?:형)?(?:을|를|이)?\s?(?:선고|확정|처분|복역|받))",
            r"(?P<v>(?:동종|이종)?\s?전과(?:\s?(?:기록|사실|이력))?(?:가|이)?\s?(?:있|없|다수|\d{1,2}회)|(?:기소유예|선고유예|보호관찰)\s?(?:처분|중|결정)|(?:교도소|구치소)\s?(?:수감|복역|출소))", alone=False),
    *_rules("HEALTH", "장애 정보",
            rf"(?P<v>{_DISABILITY}(?:인)?(?:\s?(?:\d급|\(?심한\s?장애\)?|중증|경증))?)",
            rf"(?:장애\s?(?:등급|정도|유형|여부))" + _LABEL + r"(?P<v>\d급|심한(?:\s?장애)?|심하지\s?않은(?:\s?장애)?|중증|경증|있음|해당)" + _END,
            r"(?P<v>장애인\s?(?:등록증|복지카드)?\s?(?:등록\s?번호|등록(?:됨|함|했|되어)|소지))"),
    # Level 2: personal details
    *_rules("BIRTH_DATE", "출생연도", r"(?<!\d)(?P<v>(?:(?:19|20)\d{2}|\d{2})년\s?생)(?=[^가-힣]|$|이|입|인|의|으로|남|여|고객|차주|직장)(?![가-힣]*\s?(?:부터|까지|이후|이전|대상))", alone=False),
    *_rules("GENDER", "성별 항목의 값", rf"{_L}(?:성별|gender|sex){_IS}(?P<v>남자|여자|남성|여성|남|여|male|female|[MF])(?=(?:입니다|이며|이고|임|으로)?(?:[\s,./)|;]|$))"),
    *_rules("GENDER", "나이·생년과 함께 적힌 성별",
            r"(?:만\s?)?\d{1,3}\s?(?:세|살)\s?[,/·|(]?\s?(?P<v>남성|여성|남자|여자|남|여)(?=\s?(?:[,/·|)\s.]|$|분|환자|고객|직원|입니다|으로|이고))",
            r"(?<=[(\[/,·|])\s?(?P<v>남성|여성|남자|여자|남|여)(?=\s?[,/·|]\s?(?:만\s?)?\d{1,3}\s?(?:세|살)|\s?[/,]\s?(?:19|20)?\d{2}[년.\-])", alone=False),
    *_rules("EDUCATION", "학력 항목의 값",
            rf"{_L}(?:최종\s?)?(?:학력(?:\s?사항)?|출신\s?(?:학교|대학교?|고교)|학위){_IS}(?P<v>{_SCHOOL}(?:\s{_MAJOR})?(?:\s?{_ENROLLED})?|{_DEGREE}|{_SHORT_SCHOOL}(?:\s?{_MAJOR})?(?:\s?{_ENROLLED}))",
            rf"{_L}(?:전공|학과|학부){_LABEL}(?P<v>[가-힣]{{2,14}})" + _END),
    *_rules("EDUCATION", "학교와 학적",
            rf"{_L}(?P<v>{_SCHOOL}(?:를|을)?(?:\s{_MAJOR})?(?:를|을|에)?(?:\s?\d{{4}}년)?\s?(?:{_ENROLLED}|\d학년))",
            rf"{_L}(?P<v>{_SCHOOL}\s{_MAJOR})",
            rf"{_L}(?P<v>{_MAJOR}(?:를|을|에)?\s?(?:{_ENROLLED}|\d학년))",
            rf"{_L}(?P<v>[가-힣]{{2,10}}(?<![결내외초통경성효])과(?:를|을|에)?\s?(?:전공|\d학년|수석\s?졸업|졸업|재학|휴학))",
            r"(?<![가-힣\d])(?P<v>(?:(?:초등|중|고등|대)학교?\s?|초|중|고|대)[1-6](?:학년)?)(?=(?:입니다|이에요|예요|이고|이며|인데|이야|재학|\s?(?:재학|학생|아들|딸|자녀)))"),
    Rule("EDUCATION", re.compile(rf"{_L}(?P<v>(?P<s>{_SHORT_SCHOOL})(?:를|을)?(?:\s{_MAJOR})?(?:를|을|에)?\s?(?:{_ENROLLED}|\d학년))"), _short_school, 41, needs_identity=True),
    *_rules("FAMILY", "혼인·가족 항목의 값",
            rf"(?:결혼|혼인|배우자)\s?(?:여부|상태|관계|유무){_IS}(?P<v>{_MARRIED}|있음|없음|유|무|Y|N|했음|안\s?함)" + _END,
            rf"(?:부양\s?가족|동거\s?가족|가족|세대원|자녀)\s?(?:수|인원|구성|관계|사항)?{_IS}(?P<v>(?:총\s?)?\d{{1,2}}\s?(?:명|인(?!분))|[1-9]남\s?[1-9]녀)"),
    *_rules("FAMILY", "혼인·가족 관계를 드러내는 표현",
            rf"{_L}(?P<v>{_MARRIED})(?!,\s?(?:상속|소송|가사|양육|위자료))(?=(?:이고|이며|입니다|이에요|예요|인데|이라|이신|임|함|했|한\s?상태|상태|\s?후|으로|한\s?지)|[,.]|$)",
            r"(?<!\d)(?P<v>[1-9]남\s?[1-9]녀)", alone=False),
    *_rules("BODY", "키·몸무게",
            rf"{_L}(?:키|신장)(?:는|은|가|이|도)?\s?[:：|]?\s?(?:약\s?|한\s?|지금\s?|현재\s?)?(?P<v>{_HEIGHT}(?:{_CM})?)(?!\s?(?:%|명|개|회|원|mm|m|~|비트|bit|바이트|자리|번)|[\d,.]\d)",
            rf"(?:몸무게|체중)(?:는|은|가|이|도)?\s?[:：|]?\s?(?:약\s?|한\s?|지금\s?|현재\s?)?(?P<v>{_WEIGHT}(?:{_KG})?)(?!\s?(?:%|명|개|회|원|~)|[\d,.]\d)",
            rf"(?<![\d.])(?P<v>1[3-9]\d(?:\.\d)?{_CM}(?:에|이고|[,/]|이랑|\s)\s?(?:몸무게\s?|체중\s?)?{_WEIGHT}{_KG})"),
    *_rules("HOBBY", "취미 항목의 값", rf"{_L}(?:취미|특기){_LABEL}(?P<v>[가-힣A-Za-z]{{2,12}}(?:,\s?[가-힣A-Za-z]{{2,12}}){{0,4}})",
            rf"{_L}취미(?:는|가)\s(?P<v>[가-힣A-Za-z]{{2,12}}?)(?=(?:입니다|이에요|예요|이고|이라|인데|이야|야|이며|거든)(?![가-힣]*[까니]\?))"),
    # Level 3: automatically generated data
    *_rules("WEB_TRACE", "쿠키 값",
            r"(?:Set-Cookie|Cookies?|쿠키(?:\s?(?:값|ID|정보))?)\s?[:=]\s?(?P<v>(?=[^\s\d]{0,80}\d)[!-~]{8,400}(?:;\s[!-~]{3,400}){0,20})",
            r"(?<![A-Za-z\d_])(?P<v>(?:JSESSIONID|PHPSESSID|ASP\.NET_SessionId|session_?id|_ga|_gid|_fbp)=[A-Za-z\d._%-]{8,200})"),
    *_rules("WEB_TRACE", "사이트 방문기록",
            r"(?:방문\s?(?:기록|이력|페이지|사이트|URL)|접속\s?(?:기록|이력|페이지|사이트|URL)|유입\s?(?:경로|URL)|검색\s?(?:기록|이력)|열람\s?(?:기록|페이지)|referr?er)\s?(?:은|는)?\s?[:=]?\s?(?P<v>https?://[!-~]{4,400})"),
)

# weak phrases used only in thorough mode
WEAK: tuple[Rule, ...] = (
    Rule("BODY", re.compile(rf"(?<![\d.])(?P<v>1[4-9]\d(?:\.\d)?{_CM})(?=[은는이가을를인에야정쯤라까도로였됐고니나지예네래]|\s?(?:이|정도|쯤|됐|나[오왔]|래)|[,.?!]|$)"), _weak("키일 수도 있는 길이"), 7, True),
    Rule("BODY", re.compile(rf"(?<![\d.])(?P<v>(?:1[0-4]\d|[3-9]\d)(?:\.\d)?{_KG})(?=[은는이가을를인에야정쯤라까도로였됐고니나지예네래]|\s?(?:이|정도|쯤|됐|나[오왔]|래)|[,.?!]|$)"), _weak("몸무게일 수도 있는 무게"), 7, True),
    Rule("EDUCATION", re.compile(rf"{_L}(?P<v>{_SCHOOL}|{_MAJOR})(?!\s?병원)" + r"(?=[은는이가을를의에도랑]|에서|\s|[,.?!]|$)"), _weak("학교나 학과일 수도 있는 낱말"), 7, True),
    Rule("SENSITIVE", re.compile(rf"{_L}(?P<v>{RELIGION})"), _weak("종교일 수도 있는 낱말"), 7, True),
    Rule("GENDER", re.compile(rf"{_L}(?P<v>남성|여성|남자|여자)(?=(?:\s?분)?(?:이|입니다|이고|이며|분|\s?환자|\s?고객))"), _weak("성별일 수도 있는 낱말"), 7, True),
    Rule("EDUCATION", re.compile(rf"{_L}(?P<v>(?:서울|연세|고려|한양|성균관|서강|중앙|경희|외|시립|건국|건|동국|홍익|홍|숙명여|이화여|국민|세종|단국|인하|아주|부산|경북|전남|전북|충남|충북|강원|제주|부경|동아|영남|계명|조선|한국외|[가-힣]{{2,3}}여)대|[가-힣]{{2,3}}(?:여고|여중|외고|과고))(?!\s?(?:병원|입구|역|로|공원|상|비))(?=[은는이가을를의에도랑]|\s|[,.?!]|$)"), _weak("학교일 수도 있는 낱말"), 7, True),
    Rule("EDUCATION", re.compile(r"(?<![가-힣\d])(?P<v>(?:(?:초등|중|고등|대)학교?\s?|초|중|고|대)?[1-6]학년|[중고][1-3])(?=[은는이가을를의에도랑인때]|\s|[,.?!]|$)"), _weak("학년일 수도 있는 낱말"), 7, True),
    Rule("SENSITIVE", re.compile(rf"{_L}(?P<v>(?:[가-힣]{{2,6}})?(?:교회|성당))(?=[은는이가을를의에도]|\s|[,.?!]|$)"), _weak("종교를 드러낼 수도 있는 낱말"), 7, True),
)
