"""Tell what a cell holds from its column title.

Values under a header row such as 'name,phone' have no label next to them, so sentence rules rarely find them.
Handles CSV, tab-separated tables (text taken from Excel) and tables split by vertical bars (|).
"""
from __future__ import annotations

import re
from typing import Callable, Iterator

from .common import IDENTITY
from .rules import Match

_HANGUL_NAME = re.compile(r"[가-힣]{2,5}|[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’.-]+(?: [A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’.-]*){0,4}")

_OTHER_TITLE = re.compile(r"^(?:합계|총계|소계|누계|총합|평균|전체|없음|미정|미상|해당 ?없음|비공개)$|(?:.명|번호|코드|일자|일시|날짜|구분|여부|부서|직급|직책|비고|메모|금액|상태|유형)$|\b(?:id|code|date|type|status|amount|city|country|state|notes?)$", re.I)
_SENTENCE = re.compile(r"[.?!]$|(?:니다|세요|다|요)\.?$")


def _shape(pattern: str) -> Callable[[str], bool]:
    compiled = re.compile(pattern)
    return lambda v: bool(compiled.fullmatch(v))


def _digits(low: int, high: int) -> Callable[[str], bool]:
    return lambda v: low <= sum(c.isdigit() for c in v) <= high and len(v) <= 40


_ANY_ID = _shape(r"(?=[^\d]{0,20}\d)[A-Za-z\d][A-Za-z\d_/-]{2,33}")
_MONEY = _shape(r"[-+]?[₩$£€]?\s?\d[\d,]*(?:\.\d+)?\s?(?:원|만원|억원|USD|KRW|GBP|SGD)?")

# (column title, type, shape of the value). The first match wins.
_COLUMNS: tuple[tuple[re.Pattern, str, Callable[[str], bool]], ...] = tuple((re.compile(p, re.I), t, f) for p, t, f in (
    (r"주민(?:등록)?번호|주민번호", "RRN", _digits(7, 13)),
    (r"외국인(?:등록)?번호", "FRN", _digits(7, 13)),
    (r"여권(?:번호)?|passport(?: ?(?:number|no|id))?", "PASSPORT", _ANY_ID),
    (r"(?:운전)?면허(?:증)?(?:번호)?|driver'?s? licen[sc]e(?: ?(?:number|no))?|dl(?: ?(?:number|no))?", "DRIVER_LICENSE", _digits(4, 16)),
    (r"ssn|social security(?: ?(?:number|no))?", "SSN", _digits(4, 9)),
    (r"nino|national insurance(?: ?(?:number|no))?", "NINO", _ANY_ID),
    (r"nric|fin|nric ?/ ?fin", "NRIC", _ANY_ID),
    (r"(?:은행 ?)?계좌(?:번호)?|환불계좌|입금계좌|(?:bank )?account ?(?:number|no)|bban", "ACCOUNT", _digits(6, 20)),
    (r"iban", "IBAN", _ANY_ID),
    (r"(?:routing|aba)(?: ?(?:number|no))?|bank routing number", "ROUTING_NO", _digits(9, 9)),
    (r"(?:신용|체크)?카드 ?번호|(?:credit |debit )?card ?(?:number|no)", "CARD", _digits(4, 19)),
    (r"cv[cv]2?|(?:credit card )?security code|보안코드", "CARD_SECRET", _digits(3, 4)),
    (r"비밀번호|패스워드|password|(?:account )?pin|passcode|api ?key", "SECRET", _shape(r"\S{4,80}")),
    (r"(?:고객|회원|예금주|수취인|수령인|주문자|신청인|계약자|담당자|직원|사원|환자|가입자|대출자|보증인|받는 ?(?:분|사람)|보낸 ?(?:분|사람))?(?: ?성?명|이름|성함)|(?:예금주|수취인|수령인|주문자|신청인|계약자|담당자|피보험자|가입자|채무자)"
     r"|(?:full |first |last |middle |given |family |customer |client |employee |account |cardholder |borrower |patient |contact |sur)?name|(?:account|card|policy) ?holder|borrower|beneficiary|cardholder", "PERSON",
     lambda v: bool(_HANGUL_NAME.fullmatch(v)) and not _OTHER_TITLE.search(v)),
    (r"(?:휴대폰|휴대전화|핸드폰|전화|연락처|전화번호|휴대폰번호|휴대전화번호|핸드폰번호|자택전화|직장전화|hp)(?: ?번호)?|(?:mobile|cell|home|work|contact)? ?(?:phone|tel|telephone|mobile)(?: ?(?:number|no))?", "PHONE", _digits(8, 15)),
    (r"(?:이메일|메일|전자우편)(?: ?주소)?|e-?mail(?: ?address)?", "EMAIL", lambda v: "@" in v),
    (r"생년월일|생일|출생일|date of birth|dob|birth ?date|birthday", "BIRTH_DATE", _digits(5, 8)),
    (r"(?:자택|배송지?|거주지|집|직장|수령지?)? ?주소|배송지|거주지|(?:street |home |mailing |billing |shipping )?address", "ADDRESS", lambda v: len(v) >= 5 and "@" not in v),
    (r"차량 ?번호|(?:license )?plate(?: ?(?:number|no))?|vin", "VEHICLE", _digits(3, 17)),
    (r"(?:고객|회원)(?: ?번호| ?id| ?코드)|(?:customer|client|member|user) ?(?:id|number|no)", "CUSTOMER_ID", _ANY_ID),
    (r"사번|사원번호|직원번호|(?:employee|staff) ?(?:id|number|no)", "EMPLOYEE_ID", _ANY_ID),
    (r"주문 ?번호|order ?(?:id|number|no)", "ORDER_NO", _ANY_ID),
    (r"운송장(?: ?번호)?|송장 ?번호|tracking ?(?:id|number|no)", "TRACKING_NO", _ANY_ID),
    (r"ip(?:v[46])?(?: ?(?:주소|address))?", "IP", _shape(r"[\da-fA-F.:]{7,39}")),
    (r"신용(?:점수|평점|등급)|(?:credit|fico) ?score", "CREDIT_SCORE", _digits(1, 4)),
    (r"(?:연|월)?소득|연봉|급여|월급|(?:annual |monthly )?(?:salary|income)", "INCOME", _MONEY),
    (r"대출(?:금액|잔액|금)?|채무(?:액)?|loan(?: ?(?:amount|balance))?|debt", "LOAN", _MONEY),
    (r"잔액|잔고|예금잔액|(?:account )?balance", "ASSET", _MONEY),
    (r"연체(?:금|액|금액|일수|횟수)?|(?:days )?(?:overdue|past due)|arrears", "DELINQUENCY", _MONEY),
    (r"병명|진단명|질병|상병명|diagnosis|medical condition", "HEALTH", lambda v: 2 <= len(v) <= 60),
    (r"직장(?:명)?|회사(?:명)?|근무처|employer|occupation", "JOB", lambda v: 2 <= len(v) <= 60),
    (r"장애(?: ?(?:등급|정도|유형|여부))", "HEALTH", _shape(r"\d급|[가-힣 ()]{1,20}|[YN]")),
    (r"성별", "GENDER", _shape(r"남|여|남자|여자|남성|여성|[MF]|(?:fe)?male|Male|Female")),
    (r"(?:최종 ?)?학력|출신 ?(?:학교|대학교?|고교)|학위|전공", "EDUCATION", _shape(r"[가-힣A-Za-z][가-힣A-Za-z ().·]{1,39}")),
    (r"(?:결혼|혼인)(?: ?(?:여부|상태|관계))?|배우자 ?(?:여부|유무)", "FAMILY", _shape(r"기혼|미혼|이혼|사별|별거|재혼|사실혼|유|무|있음|없음|[YN]")),
    (r"(?:부양 ?|동거 ?)?가족 ?(?:수|관계|사항|구성)|자녀 ?수", "FAMILY", _shape(r"\d{1,2} ?(?:명|인)?|[가-힣\d ,·]{1,30}")),
    (r"(?:키|신장)(?: ?\(?cm\)?)?", "BODY", _shape(r"(?:1\d\d|2[01]\d|[5-9]\d)(?:\.\d)?(?: ?cm)?")),
    (r"(?:몸무게|체중)(?: ?\(?kg\)?)?", "BODY", _shape(r"(?:1\d\d|[1-9]\d)(?:\.\d)?(?: ?kg)?")),
    (r"취미|특기", "HOBBY", _shape(r"[가-힣A-Za-z][가-힣A-Za-z ,/·]{1,39}")),
    (r"종교|지지 ?정당|정치 ?성향|인종|민족|성적 ?(?:지향|취향)", "SENSITIVE", _shape(r"[가-힣A-Za-z][가-힣A-Za-z ]{0,19}")),
    (r"(?:현재|실시간|최종|최근|접속) ?위치|위치 ?정보|위도|경도|위경도|gps(?: ?(?:좌표|위치))?", "LOCATION", lambda v: bool(re.search(r"\d{1,3}\.\d{2,}|[가-힣]{2}", v)) and len(v) <= 60),
    (r"쿠키(?: ?(?:값|id))?|cookies?|session ?id|세션 ?id", "WEB_TRACE", _shape(r"(?=\S{0,80}\d)\S{8,400}")),
    (r"방문 ?(?:기록|이력|페이지|url)|접속 ?(?:페이지|url)|referr?er", "WEB_TRACE", _shape(r"(?:https?://|/)\S{1,400}")),
))
# Columns that are personal data only in a table about people. Avoids confirming, say, the coordinates of branch offices.
_ABOUT_PERSON = {"GENDER", "EDUCATION", "FAMILY", "BODY", "HOBBY", "SENSITIVE", "LOCATION", "WEB_TRACE"}
_MAX_COLUMNS = 200


def _cells(line: str, base: int, sep: str) -> list[tuple[int, int]] | None:
    """(start, end) of each cell. Separators inside quoted cells do not split."""
    out, i, n = [], 0, len(line)
    while True:
        j = i
        while j < n and line[j] in " \t" and line[j] != sep:
            j += 1
        if j < n and line[j] == '"':
            k = j + 1
            while k < n and (line[k] != '"' or line[k:k + 2] == '""'):
                k += 2 if line[k:k + 2] == '""' else 1
            if k >= n:
                return None
            out.append((base + j + 1, base + k))
            i = line.find(sep, k)
        else:
            k = line.find(sep, i)
            a, b = i, n if k < 0 else k
            while a < b and line[a].isspace():
                a += 1
            while b > a and line[b - 1].isspace():
                b -= 1
            out.append((base + a, base + b))
            i = k
        if i < 0 or len(out) > _MAX_COLUMNS:
            return out
        i += 1


def is_title(value: str) -> bool:
    value = re.sub(r"[\s_\\]+", " ", value).strip()
    return len(value) <= 40 and any(p.fullmatch(value) for p, _, _ in _COLUMNS)


def _pairs(text: str, cells: list[tuple[int, int]], head: dict) -> list[tuple[int, int]] | None:
    """For a line where titles and values alternate, as in '성명 | 홍길동 | 연락처 | 010-...', the (title, value) cell numbers."""
    filled = [i for i, (a, b) in enumerate(cells) if a < b]
    if not head or len(filled) % 2 or any(i in head for i in filled[1::2]) or len(head) * 2 < len(filled):
        return None
    if any(i not in head and len(text[slice(*cells[i])]) > 25 for i in filled[::2]):
        return None
    return [(k, v) for k, v in zip(filled[::2], filled[1::2]) if k in head]


def _header(text: str, cells: list[tuple[int, int]]) -> dict[int, tuple[str, Callable[[str], bool], str]]:
    found = {}
    for i, (a, b) in enumerate(cells):
        if not 0 < b - a <= 40:
            continue
        title = re.sub(r"[\s_\\]+", " ", text[a:b].strip("*# ")).strip().rstrip(".")
        for pattern, kind, shape in _COLUMNS:
            if pattern.fullmatch(title):
                found[i] = kind, shape, title
                break
    return found


def _sure(kind: str, titles: dict) -> bool:
    return kind not in _ABOUT_PERSON or any(v[0] in IDENTITY for v in titles.values())


def _record(text: str, base: int, end: int, sep: str, width: int) -> int:
    """End of the whole CSV record when a quoted cell holds line breaks. Returns end unchanged when no closing quote fits."""
    last = end
    for _ in range(50):
        if last >= len(text):
            break
        last = text.find("\n", last + 1)
        last = len(text) if last < 0 else last
        if text.count('"', base, last) % 2 == 0:
            cells = _cells(text[base:last], base, sep)
            return last if cells and abs(len(cells) - width) <= 1 else end
    return end


def _csv_header(text: str, line: str, pos: int, width: int) -> bool:
    """With only one known title, a comma-separated line is a header only if the next line has as many cells and neither reads like a sentence."""
    end = text.find("\n", pos)
    end = len(text) if end < 0 else end
    if text.count('"', pos, end) % 2 and _cells(text[pos:end], pos, ",") is None:
        end = _record(text, pos, end, ",", width)
    row = text[pos:end]
    cells = _cells(row, 0, ",") if row.strip() else None
    return cells is not None and len(cells) == width and not _loose(line) and not _loose(row)


def _loose(line: str) -> bool:
    """Commas followed by spaces, or "name": "value" as in JSON. Then the line may not be CSV."""
    return re.search(r",\s", re.sub(r'"[^"]*"', "", line.strip())) is not None or re.search(r'"\s?:', line) is not None


def _only_title(text: str, cells: list[tuple[int, int]], head: dict) -> bool:
    """Is a line with one known title a header row? Values such as names can be any word, so for them the other cells must look like titles too."""
    others = [text[a:b] for i, (a, b) in enumerate(cells) if i not in head and a < b]
    if all(k not in IDENTITY and k != "ADDRESS" for k, _, _ in head.values()) or all(t.lower() in ("name", "이름") for _, _, t in head.values()):
        return False  # 'Name,Status' can list products, and 'Year,Balance' is not about a person
    strict = {"PERSON", "ADDRESS", "HEALTH", "JOB", "SECRET", *_ABOUT_PERSON}
    return bool(others) and all(re.search(r"[A-Za-z가-힣]", v) and not re.search(r"\d|[/:]", v) and
                                (_OTHER_TITLE.search(v) or is_title(v) or not any(k in strict for k, _, _ in head.values())) for v in others)


def csv_rows(text: str, sep: str) -> Iterator[list[tuple[int, int]]]:
    """(start, end) of each cell in each record of a CSV file, without the quotes. Quoted cells can hold separators and line breaks."""
    field = re.compile(rf'(?:"((?:[^"]|"")*)"|([^{sep}\r\n]*))({sep}|\r?\n|\r|\Z)')
    pos, row = 0, []
    while pos <= len(text) and (m := field.match(text, pos)):
        row.append(m.span(1) if m[1] is not None else m.span(2))
        if m[3] != sep:
            yield row
            row = []
            if m.end() >= len(text):
                break
        pos = m.end()


def find_tables(text: str, allowed: set[str], ko: bool, bounds: list[tuple[int, int]] | None = None) -> Iterator[Match]:
    """bounds collects the position of every cell in comma-separated rows."""
    columns: dict = {}
    sep, width, heads = "", 0, {}
    pos = 0
    while pos <= len(text):
        base, end = pos, text.find("\n", pos)
        end = len(text) if end < 0 else end
        if columns and sep != "|" and text.count('"', base, end) % 2 and _cells(text[base:end], base, sep) is None:
            end = _record(text, base, end, sep, width)
        line, pos = text[base:end], end + 1
        side = next((s for s in "\t|" if s in line), "")
        if side:
            row = _cells(line, base, side) or []
            titles = _header(text, row)
            pairs = _pairs(text, row, titles)
            # 'SSN | Status' looks like a title and its value, but no value fits its title, so it may be a header row.
            if pairs and (any(titles[k][1](text[slice(*row[v])]) for k, v in pairs) or not _only_title(text, row, titles)):
                for k, v in pairs:
                    (kind, shape, title), (a, b) = titles[k], row[v]
                    if kind in allowed and shape(text[a:b]):
                        yield Match(kind, a, b, _sure(kind, titles), f"'{title}' 칸의 값" if ko else f"value next to '{title}'", 90)
                columns = {}
                continue
        if columns:
            if re.fullmatch(r"[\s|:+-]+", line) and "-" in line:
                continue  # separator line of a Markdown table
            cells = _cells(line, base, sep) if sep in line or width == 1 else None
            # Excel leaves out trailing blank cells, so a row can be shorter than the header.
            if cells and (abs(len(cells) - width) <= 1 or sep == "\t" and 2 <= len(cells) < width):
                again = _header(text, cells)
                if len(again) < 2:
                    if bounds is not None and sep == "," and len(cells) == width and not _loose(line):
                        bounds += cells
                    for i, (kind, shape, title) in columns.items():
                        if i < len(cells):
                            a, b = cells[i]
                            if a < b and shape(text[a:b]) and not is_title(text[a:b]):
                                yield Match(kind, a, b, _sure(kind, heads), f"'{title}' 열의 값" if ko else f"value in the '{title}' column", 90)
                    continue
            columns = {}
        for s in "\t|,":
            if line.count(s) < 1:
                continue
            cells = _cells(line, base, s)
            head = _header(text, cells) if cells else {}
            # A single column title may be a sentence, so treat it as a table only when every cell is short.
            if any(_SENTENCE.search(text[a:b]) for i, (a, b) in enumerate(cells or ()) if i not in head):
                continue
            if len(head) >= 2 or head and all(b - a <= 25 for a, b in cells) and (s != "," or _only_title(text, cells, head) and _csv_header(text, line, pos, len(cells))):
                columns = {i: v for i, v in head.items() if v[0] in allowed}
                heads = head
                sep, width = s, len(cells)
                break
