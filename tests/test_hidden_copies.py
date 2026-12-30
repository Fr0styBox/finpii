"""Values that used to stay in a file, or in text split over lines and cells. All values are made up."""
import io
import json
import re
import time
import zipfile

import pytest

from finpii import scan
from finpii.files import read_bytes
from test_files import W, make_pdf, make_zip
from test_redact import R, RELS, S, everything, masked

C = 'xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"'


def part(data, name):
    return zipfile.ZipFile(io.BytesIO(data)).read(name).decode()


def redacted(text, country):
    return scan(text, country=country).redact()


# ── Text ──

@pytest.mark.parametrize("country, text, expected", [
    ("us", '{"private_key":"0x' + "39bc" * 16 + '"}', '{"private_key":"[Wallet key or recovery phrase]"}'),
    ("us", '{"privateKey": "' + "39bc" * 16 + '"}', '{"privateKey": "[Wallet key or recovery phrase]"}'),
    ("us", "Seed phrase: summer carry admit spin dove guard\nsilver forest swing venue dash orange", "Seed phrase: [Wallet key or recovery phrase]"),
    ("us", "Card number: 4812 3763\n8410 7920", "Card number: [Card number]"),
    ("us", "Card number: 4812 3763 8410 7920 645", "Card number: [Card number]"),
    ("us", "SSN:\n218574812\nAnnual income:\n$52,400\nCredit score:\n733", "SSN:\n[Social Security number]\nAnnual income:\n[Income]\nCredit score:\n[Credit score]"),
    ("us", "Name: Alex Wu Phone: 218-555-0123", "Name: [Name] Phone: [Phone number]"),
    ("us", '{"pin":"6719","otp":"558139","password":"Plum227B!"}', '{"pin":"[Password or code]","otp":"[Password or code]","password":"[Password or code]"}'),
    ("us", "GET /u?email=teal514%40example.org&page=2", "GET /u?email=[Email]&page=2"),
    ("sg", "NRIC: s2781546d", "NRIC: [NRIC/FIN]"),
    ("uk", "NI number: ab 32 57 16 c", "NI number: [National Insurance number]"),
    ("uk", "Sort code / Account: 16 71 03 / 83527462", "Sort code / Account: [Bank account]"),
    ("us", '{"password":"Blue7C,mode=red\\"&x=1","pin":6719,"note":"OK"}', '{"password":"[Password or code]","pin":[Password or code],"note":"OK"}'),
    ("us", '{"pin":"2334","otp":"123 456"}', '{"pin":"[Password or code]","otp":"[Password or code]"}'),
    ("us", '{"salary":82500.385,"state":"IL"}', '{"salary":[Income],"state":"IL"}'),
    ("us", "Seed phrase: summer carry admit spin dove guard below enter swing venue dash orange\nplease enter the code", "Seed phrase: [Wallet key or recovery phrase]\nplease enter the code"),
    ("us", "Message:\nDear Zorlan,\nSSN:\n218574812", "Message:\nDear [Name],\nSSN:\n[Social Security number]"),
    ("us", "Bankruptcy type: Chapter 13", "Bankruptcy type: [Bankruptcy or debt arrangement]"),
    ("us", "Customer Alex Wu is in Chapter 11.", "Customer [Name] is in [Bankruptcy or debt arrangement]."),
    ("kr", "신용점수 742,2026년 기준", "신용점수 [신용평점·등급],2026년 기준"),
    ("kr", "주민등록번호는 910714-2 345 678입니다.", "주민등록번호는 [주민등록번호]입니다."),
    ("kr", "주민등록번호는 ９１０７１４－２ ３４５ ６７８입니다.", "주민등록번호는 [주민등록번호]입니다."),
    ("kr", "본인인증번호 [392751]를 입력해 주세요.", "본인인증번호 [[비밀번호·인증번호]]를 입력해 주세요."),
    ("kr", "김민준님, 연소득은 7천2백50만원입니다.", "[이름]님, 연소득은 [소득정보]입니다."),
    ("kr", "성명: 사이", "성명: [이름]"),
    ("kr", "성명:\n김민준\n연봉:\n5,200만원", "성명:\n[이름]\n연봉:\n[소득정보]"),
])
def test_value_is_masked_whole(country, text, expected):
    assert redacted(text, country) == expected


@pytest.mark.parametrize("country, text", [
    ("us", "Recovery: please use the new link from your email and enter your details below."),
    ("us", "Notes:\nThe next meeting is on Monday.\nTopic:\nBudget"), ("us", "Assessed Income:\nProperty Value: $450,000"),
    ("us", "Name, please call me\nThanks, bye now"), ("us", "Name,Title\nReport,Final\nBudget,Draft"), ("us", "Error code 404123"),
    ("us", '{\n "Fund": "Global Bonds",\n "Name": 7,\n "Allocation": 30,\n "Weight": 2\n}'), ("us", "| Name | N/A |\n| Model | N/A |"),
    ("us", "https://example.com/password_reset&scope=openid%20profile"),
    ("us", "See logo@2x.png"), ("us", "Name,Status\nBasic,Active\nPremium,Retired"), ("us", "Year,Balance\n2025,108920\n2026,238145"), ("us", "Customer: Red Maple LLC"),
    ("us", "2026 is your discount code for the winter sale."), ("us", "02154 is your ZIP code."), ("us", "As noted in Chapter 7, see below."),
    ("sg", "Customers with CBS risk grade AA can apply."), ("sg", "Operating costs: Office 36500000"), ("sg", "Home 3650 1234 sq ft"),
    ("kr", "인증번호 1234자리를 입력하세요"), ("kr", "세금계산서\n품목,금액,잔액\n연필,1000,200"),
    ("kr", "신용점수 700점 이상인 고객은 우대금리를 받습니다."), ("kr", "60세 미만인 고객"), ("kr", "인증번호 6자리를 입력하세요"),
])
def test_ordinary_text_stays(country, text):
    assert redacted(text, country) == text


@pytest.mark.parametrize("text, expected", [
    ('SSN,Status,Salary\n218574812,OK,85400\n236713712,"Payment\non hold",62500\n217524863,OK,73800',
     'SSN,Status,Salary\n[S],OK,[I]\n[S],"Payment\non hold",[I]\n[S],OK,[I]'),
    ('SSN,Status,Salary\n218574812,a "stray,85400\n236713712,OK,62500\n', 'SSN,Status,Salary\n[S],a "stray,[I]\n[S],OK,[I]\n'),
    ('SSN\tItem\n218574812\tMonitor 15"\n236713712\tMonitor 17"', 'SSN\tItem\n[S]\tMonitor 15"\n[S]\tMonitor 17"'),
    ("SSN,Account No.,FICO Score\r\n218574812,15627890,733\r\n", "SSN,Account No.,FICO Score\r\n[S],[A],[F]\r\n"),
    ("SSN\tStatus\n218574812\tOK\n236713712\tOK", "SSN\tStatus\n[S]\tOK\n[S]\tOK"),
    ("SSN,Status\n218574812,Active", "SSN,Status\n[S],Active"),
    ("Address,Status\n36 Rain Street,Pending\n42 River Lane,Ready", "Address,Status\n[D],Pending\n[D],Ready"),
    ("SSN\t218574812\tStatus\tOK", "SSN\t[S]\tStatus\tOK"),
])
def test_tables(text, expected):
    short = {"Social Security number": "S", "Income": "I", "Bank account": "A", "Credit score": "F", "Address": "D"}
    assert re.sub(r"\[([^\]]+)\]", lambda m: f"[{short[m[1]]}]", redacted(text, "us")) == expected


@pytest.mark.parametrize("count", [49, 50, 51, 52])
def test_name_at_the_very_end(count):
    text = "".join(f"Name: Rae Vel{chr(97 + i % 26)}{chr(97 + i // 26)}\n" for i in range(count)) + "Name: Rae Wu\nReference: Rae Wu"
    result = scan(text, country="us")
    assert result.redact() == "Name: [Name]\n" * (count + 1) + "Reference: [Name]" and result.entities[-1].end == len(text)


@pytest.mark.parametrize("text", ["고객센터 02-234-5678, 한도 500만원", "대출 상담 02-234-5678, LTV 70% 적용", "담당 부서 02-234-5678, 2025년 생산량 보고서"])
def test_a_company_phone_number_is_not_a_person(text):
    assert redacted(text, "kr") == text.replace("02-234-5678", "[전화번호]")


def test_many_different_names_stay_fast():
    def document(n):
        return "".join(f"Name: Rae Vel{chr(97 + i % 26)}{chr(97 + i // 26 % 26)}{chr(97 + i // 676 % 26)}\n---\n" for i in range(n))
    start = time.perf_counter()
    assert redacted(document(16000), "us") == "Name: [Name]\n---\n" * 16000
    assert time.perf_counter() - start < 15


# ── JSON and HTML ──

def test_json_escaped_copy():
    _, out = masked(rb'{"ssn":"218-57-4812","copy":"218\u002d57\u002d4812","html":"\u003cb\u003e","slash":"\\u002d","q":"\u0022"}', ".json", country="us")
    assert json.loads(out) == {"ssn": "[Social Security number]", "copy": "[Social Security number]", "html": "<b>", "slash": "\\u002d", "q": '"'}
    assert rb"\u003cb\u003e" in out


@pytest.mark.parametrize("address", ["teal514%40example.org", "teal514&#64;example.org", "teal514&#x40;example.org", "%74eal514%40example.org"])
def test_html_address_in_a_link(address):
    _, out = masked(f'<a href="mailto:{address}?a=1%26b">write &amp; send</a>'.encode(), ".html", country="us")
    assert out.decode() == '<a href="mailto:[Email]?a=1%26b">write &amp; send</a>'


def saved(text, suffix, country="us"):
    return masked(text.encode(), suffix, country=country)[1].decode()


@pytest.mark.parametrize("text, expected", [
    (r'{"note":"Line 1\nteal514\u0040example.org","state":"OK"}', r'{"note":"Line 1\n[Email]","state":"OK"}'),
    (r'{"note":"Line 1\nteal514@example.org","state":"OK"}', r'{"note":"Line 1\n[Email]","state":"OK"}'),
    (r'{"note":"\u0022teal514@example.org\u0022"}', r'{"note":"\u0022[Email]\u0022"}'),
    (r'{"password":"Blue7C\u0022,mode=red","note":"OK"}', '{"password":"[Password or code]","note":"OK"}'),
    ('{"teal514@example.org":1,"blue515@example.org":2,"a":{"teal514@example.org":3}}', '{"[Email]":1,"[Email 2]":2,"a":{"[Email]":3}}'),
    ('{"salary":82500.385,"state":"IL"}', '{"salary":"[Income]","state":"IL"}'),
])
def test_json_stays_valid(text, expected):
    json.loads(expected)
    assert saved(text, ".json") == expected


@pytest.mark.parametrize("text", ['{"note": "(218) 555-0123", "a": "Pending", "otp": "$82,500"}', '{"pin": ["4111 1111 1111 1111"], "a": 1, "name": [[], "$82,500", "Password: Blue7C&x"]}'])
def test_json_with_a_known_value_at_the_end_does_not_hang(text):
    assert len(json.loads(saved(text, ".json"))) == len(json.loads(text))


@pytest.mark.parametrize("text, expected", [
    ('<a href="/o?otp=123%20456" title="n">Read</a>', '<a href="/o?otp=[Password or code]" title="n">Read</a>'),
    ('<a href="/o?password=Red%207%21&amp;page=2">Read</a>', '<a href="/o?password=[Password or code]&amp;page=2">Read</a>'),
    ('<a href="/o?note=OTP%3A%20234618&amp;page=2">Read</a>', '<a href="/o?note=OTP%3A%20[Password or code]&amp;page=2">Read</a>'),
    ("<input value=218%2D57%2D4812 name=ref>", '<input value="[Social Security number]" name=ref>'),
    ("<input value=218-57-4812 name=ref>", '<input value="[Social Security number]" name=ref>'),
    ('<img src="/static/logo%402x.png" alt="logo"><a href="/d/review@draft.pdf">x</a>', '<img src="/static/logo%402x.png" alt="logo"><a href="/d/review@draft.pdf">x</a>'),
    ('<script>var a="Password: Blue7C&x";</script><p>ok</p>', '<script>var a="Password: [Password or code]";</script><p>ok</p>'),
])
def test_html_keeps_its_structure(text, expected):
    assert saved(text, ".html") == expected


@pytest.mark.parametrize("country, text, expected", [
    ("us", "Address,Status\n36 Rain Street, Pending\n42 River Lane, Ready", "Address,Status\n[Address], Pending\n[Address], Ready"),
    ("us", "Address,City,State,ZIP\n36 Rain Street,Rockfall,AZ,86000", "Address,City,State,ZIP\n[Address],[Address],[Address],[Address]"),
    ("us", "Info,Note\nPassword: Blue7C,Active", "Info,Note\nPassword: [Password or code],Active"),
    ("us", 'A,B\n"x Password: Blue7C&x15""",OK', 'A,B\n"x Password: [Password or code]",OK'),
    ("us", "A,B,C\nPassword: Blue7C,ok,Password: Red8D", "A,B,C\nPassword: [Password or code],ok,Password: [Password or code]"),
    ("us", 'SSN,Status\n218574812,"Payment\non hold"\n236713712,OK', 'SSN,Status\n[Social Security number],"Payment\non hold"\n[Social Security number],OK'),
    ("uk", "Bank,Account,Status\nSort code: 167103,83527462,Active", "Bank,Account,Status\nSort code: [Bank account],[Bank account],Active"),
])
def test_csv_keeps_its_columns(country, text, expected):
    assert saved(text, ".csv", country) == expected


# ── Word ──

def paragraph(xml):
    return make_zip({"word/document.xml": f"<w:document {W}><w:p>{xml}</w:p></w:document>"})


@pytest.mark.parametrize("xml", [
    '<w:del w:id="1"><w:r><w:delText>SSN: 218-57-</w:delText></w:r><w:r><w:delText>4812</w:delText></w:r></w:del>',
    '<w:del w:id="1"><w:r><w:delText>SSN: 218-57-</w:delText></w:r></w:del><w:del w:id="2"><w:r><w:delText>4812</w:delText></w:r></w:del>',
    # The label was kept and only the number was deleted.
    '<w:r><w:t xml:space="preserve">SSN: </w:t></w:r><w:del w:id="1"><w:r><w:delText>21857</w:delText></w:r><w:r><w:delText>4812</w:delText></w:r></w:del><w:ins w:id="2"><w:r><w:t>on file</w:t></w:r></w:ins>',
])
def test_docx_deleted_value_in_pieces(xml):
    _, out = masked(paragraph(xml), ".docx", country="us")
    left = re.sub(r"<[^>]*>", "", part(out, "word/document.xml"))
    assert "[Social Security number]" in left and "4812" not in left and "218" not in left


def test_docx_separate_deletions_are_not_joined():
    data = paragraph('<w:del w:id="1"><w:r><w:delText>21857</w:delText></w:r></w:del><w:r><w:t xml:space="preserve"> items </w:t></w:r><w:del w:id="2"><w:r><w:delText>4812</w:delText></w:r></w:del>')
    assert part(masked(data, ".docx", country="us")[1], "word/document.xml") == part(data, "word/document.xml")


def runs(*parts):
    """'text' is kept, '-text' was deleted, '+text' was inserted."""
    return "".join(f'<w:del w:id="1"><w:r><w:delText xml:space="preserve">{p[1:]}</w:delText></w:r></w:del>' if p[0] == "-" and len(p) > 1 else
                   f'<w:ins w:id="2"><w:r><w:t xml:space="preserve">{p[1:]}</w:t></w:r></w:ins>' if p[0] == "+" else f'<w:r><w:t xml:space="preserve">{p}</w:t></w:r>' for p in parts)


@pytest.mark.parametrize("parts, kept, gone", [
    (("Name: ", "-Alex Wu", "+On file", " Order ID: 42"), ("On file", "Order ID: 42"), ("Alex", "Wu")),
    (("-Alex Wu", "+Customer", " Order History"), ("Customer", "Order History"), ("Alex", "Wu")),
    (("SSN: 218-57", "--", "+ ", "4812"), ("SSN: ",), ("218", "4812")),   # only the hyphen was changed
    (("SSN: 21857", "+ ", "4812", "-."), ("SSN: ",), ("218", "4812")),
    (("Email: ", "-teal514@", "-example.org", "+on file"), ("on file",), ("teal514", "example")),
])
def test_docx_text_before_and_after_the_changes(parts, kept, gone):
    left = re.sub(r"<[^>]*>", "", part(masked(paragraph(runs(*parts)), ".docx", country="us")[1], "word/document.xml"))
    assert all(k in left for k in kept) and not any(g in left for g in gone)


def test_docx_field_code_in_pieces():
    _, out = masked(paragraph('<w:r><w:instrText>HYPERLINK "mailto:teal514@</w:instrText></w:r><w:r><w:instrText>example.org"</w:instrText></w:r>'), ".docx", country="us")
    assert "teal514" not in everything(out) and "example.org" not in everything(out)


# ── Excel ──

def sheet(rows, **more):
    return make_zip({
        "xl/workbook.xml": f'<workbook {S}><sheets><sheet name="My Data" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{RELS}"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": f"<worksheet {S}><sheetData>{rows}</sheetData></worksheet>", **more})


def formula(text, value=""):
    return f'<row r="1"><c r="A1" t="str"><f>{text}</f><v>{value}</v></c></row>'


@pytest.mark.parametrize("text", ['"SSN: 218-57-"&amp;"4812"', '"SSN: 218-57-4812"', '"SSN: "&amp;218574812', '"SSN: 218-57-" &amp; "4812" &amp; B1', 'IF(B1="","SSN: 218-57-4812","")'])
@pytest.mark.parametrize("value", ["", "x"])
def test_xlsx_value_inside_a_formula(text, value):
    _, out = masked(sheet(formula(text, value)), ".xlsx", country="us")
    assert not re.search(r"4812|218", everything(out)) and "[Social Security number]" in everything(out)


@pytest.mark.parametrize("text", ["SUM(B5:B7)", 'IF(A2="OK","Done","")', 'TEXT(B2,"yyyy-mm-dd")', 'B2&amp;" items"', "B2*1250", 'TEXT(A2,"000-000-0000")', '"He said ""hi"""'])
def test_xlsx_other_formulas_stay(text):
    data = sheet(formula(text))
    assert part(masked(data, ".xlsx", country="us")[1], "xl/worksheets/sheet1.xml") == part(data, "xl/worksheets/sheet1.xml")


def test_xlsx_sum_next_to_text_in_a_formula():
    _, out = masked(sheet(formula('A2+2&amp;" SSN: 218-57-4812"', "x")), ".xlsx", country="us")
    assert '<f>A2+2&amp;" SSN: [Social Security number]"</f>' in part(out, "xl/worksheets/sheet1.xml")


SCORES = ('<row r="1"><c r="A1" t="inlineStr"><is><t>Customer Name</t></is></c><c r="B1" t="inlineStr"><is><t>FICO Score</t></is></c><c r="C1" t="inlineStr"><is><t>Visits</t></is></c></row>'
          '<row r="2"><c r="A2" t="inlineStr"><is><t>Alex Wu</t></is></c><c r="B2"><v>733</v></c><c r="C2"><v>733</v></c></row>'
          '<row r="3"><c r="A3" t="inlineStr"><is><t>Dana Reed</t></is></c><c r="B3"><v>694</v></c><c r="C3"><v>12</v></c></row>')


def series(column, *values, sheet_name="'My Data'"):
    points = "".join(f'<c:pt idx="{i}"><c:v>{v}</c:v></c:pt>' for i, v in enumerate(values))
    return f"<c:val><c:numRef><c:f>{sheet_name}!${column}$2:${column}$3</c:f><c:numCache>{points}</c:numCache></c:numRef></c:val>"


def test_xlsx_chart_copies_of_short_scores():
    chart = f"<c:chart {C}>{series('B', 733, 694)}{series('C', 733, 12)}</c:chart>"
    new = part(masked(sheet(SCORES, **{"xl/charts/chart1.xml": chart}), ".xlsx", country="us")[1], "xl/charts/chart1.xml")
    assert re.findall(r"<c:v>(\d+)</c:v>", new) == ["0", "0", "733", "12"]  # the visits are not personal data


def test_xlsx_chart_with_a_named_range():
    book = (f'<workbook {S}><sheets><sheet name="My Data" sheetId="1" r:id="rId1"/></sheets><definedNames><definedName name="Scores">\'My Data\'!$B$2:$B$3</definedName>'
            '<definedName name="Visits" localSheetId="0">\'My Data\'!$C$2:$C$3</definedName></definedNames></workbook>')
    chart = f"<c:chart {C}>{series('B', 733, 694)}{series('C', 733, 12)}</c:chart>".replace("'My Data'!$B$2:$B$3", "Scores").replace("'My Data'!$C$2:$C$3", "'My Data'!Visits")
    new = part(masked(sheet(SCORES, **{"xl/workbook.xml": book, "xl/charts/chart1.xml": chart}), ".xlsx", country="us")[1], "xl/charts/chart1.xml")
    assert re.findall(r"<c:v>(\d+)</c:v>", new) == ["0", "0", "733", "12"]


def test_docx_chart_with_its_workbook():
    data = make_zip({
        "word/document.xml": f"<w:document {W}><w:p><w:r><w:t>Report</w:t></w:r></w:p></w:document>",
        "word/charts/chart1.xml": f"<c:chart {C}>{series('B', 733, 694)}{series('C', 733, 12)}</c:chart>",
        "word/charts/_rels/chart1.xml.rels": f'<Relationships xmlns="{RELS}"><Relationship Id="rId1" Target="../embeddings/book.xlsx"/></Relationships>',
        "word/embeddings/book.xlsx": sheet(SCORES)})
    new = part(masked(data, ".docx", country="us")[1], "word/charts/chart1.xml")
    assert re.findall(r"<c:v>(\d+)</c:v>", new) == ["0", "0", "733", "12"]


def test_xlsx_pivot_copies_of_short_scores():
    pivot = (f'<pivotCacheDefinition {S}><cacheSource type="worksheet"><worksheetSource ref="A1:C3" sheet="My Data"/></cacheSource><cacheFields>'
             '<cacheField name="Customer Name"><sharedItems><s v="Alex Wu"/><s v="Dana Reed"/></sharedItems></cacheField>'
             '<cacheField name="FICO Score"><sharedItems containsNumber="1" minValue="694" maxValue="733"><n v="733"/><n v="694"/></sharedItems></cacheField>'
             '<cacheField name="Visits"><sharedItems containsNumber="1" minValue="12" maxValue="733"><n v="733"/><n v="12"/></sharedItems></cacheField></cacheFields></pivotCacheDefinition>')
    new = part(masked(sheet(SCORES, **{"xl/pivotCache/pivotCacheDefinition1.xml": pivot}), ".xlsx", country="us")[1], "xl/pivotCache/pivotCacheDefinition1.xml")
    assert "694" not in new and "Alex" not in new and 'containsNumber="1"><n v="0"/><n v="0"/>' in new
    assert 'minValue="12" maxValue="733"><n v="733"/><n v="12"/>' in new


# ── PDF ──

def test_pdf_box_that_takes_its_value_from_the_parent_field():
    pytest.importorskip("pypdfium2")
    import pypdfium2
    data = form_pdf()
    assert "SSN: 218-57-4812" in read_bytes(data, ".pdf").text
    result, out = masked(data, ".pdf", country="us")
    assert "218-57-4812" in {e.text for e in result.entities}
    page = pypdfium2.PdfDocument(out)[0]
    picture = page.render(scale=1)
    pixels, size = bytes(picture.buffer), picture.stride // picture.width
    for left, bottom, right, top in ((72, 600, 272, 620), (72, 500, 272, 520)):  # both boxes of the field are black
        for y in range(picture.height - top + 3, picture.height - bottom - 3):
            assert max(pixels[y * picture.stride + (left + 3) * size:y * picture.stride + (right - 3) * size]) < 40


def form_pdf():
    objects = ["<</Type/Catalog/Pages 2 0 R/AcroForm<</Fields[5 0 R]/DR<</Font<</F 4 0 R>>>>/DA(/F 12 Tf 0 g)>>>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
               "<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Resources<</Font<</F 4 0 R>>>>/Annots[6 0 R 7 0 R]>>",
               "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>", "<</FT/Tx/T(SSN)/V(218-57-4812)/Kids[6 0 R 7 0 R]>>",
               *(f"<</Type/Annot/Subtype/Widget/Parent 5 0 R/P 3 0 R/F 4/Rect[72 {y} 272 {y + 20}]/DA(/F 12 Tf 0 g)>>" for y in (600, 500))]
    out, at = b"%PDF-1.7\n", []
    for i, o in enumerate(objects, 1):
        at.append(len(out))
        out += f"{i} 0 obj{o}endobj\n".encode()
    table = "".join(f"{a:010d} 00000 n \n" for a in at)
    return out + f"xref\n0 {len(at) + 1}\n0000000000 65535 f \n{table}trailer<</Size {len(at) + 1}/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF".encode()
