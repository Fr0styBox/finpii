"""Saving a masked copy of a file. All values are made up."""
import io
import json
import re
import zipfile

import pytest

from finpii import RedactionError, UnsupportedFile, read_file, redact_file, scan_file
from finpii.cli import main
from finpii.files import read_bytes
from finpii.redact import _Office, redact_bytes
from finpii import Scanner
from test_files import W, make_pdf, make_zip

R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
S = f'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="{R}"'


def masked(data, suffix, **options):
    levels = options.pop("levels", (1, 2, 3))
    result, out = redact_bytes(Scanner(**options).scan, data, suffix, levels)
    return result, out


def everything(data):
    """All text in a zip. Text split by tags is joined too."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        raw = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())
    return raw + re.sub(r"<[^>]*>", "", raw)


# ── Word ──

DOCX = {
    "word/document.xml": f"""<?xml version="1.0"?><w:document {W} xmlns:unused="urn:x" xmlns:r="{R}"><w:body>
<w:p><w:r><w:rPr><w:b/></w:rPr><w:t>성명: 김</w:t></w:r><w:r><w:rPr><w:i/></w:rPr><w:t>서윤</w:t></w:r><w:r><w:t xml:space="preserve"> 님 &amp; 가족</w:t></w:r></w:p>
<w:p><w:r><w:t>연락처 010-1234-5678</w:t></w:r><w:del w:author="박도현" w:id="1"><w:r><w:delText>예전 번호 010-9999-8888</w:delText></w:r></w:del></w:p>
<w:p><w:r><w:instrText>HYPERLINK "mailto:seoyun@example.com"</w:instrText></w:r></w:p></w:body></w:document>""",
    "word/_rels/document.xml.rels": f'<Relationships xmlns="{RELS}"><Relationship Id="rId1" Type="{R}/hyperlink" Target="mailto:seoyun%40example.com" TargetMode="External"/></Relationships>',
    "docProps/core.xml": "<a>박도현</a>", "customXml/item1.xml": "<신청><이름>김서윤</이름></신청>",
}


def test_docx_keeps_formatting_and_cleans_hidden_copies():
    result, out = masked(make_zip(DOCX), ".docx")
    body = zipfile.ZipFile(io.BytesIO(out)).read("word/document.xml").decode()
    assert '<w:b/></w:rPr><w:t>성명: [이름]</w:t>' in body and '<w:i/></w:rPr><w:t></w:t>' in body
    assert " 님 &amp; 가족" in body and 'xmlns:unused="urn:x"' in body  # places that were not edited stay as they were
    left = everything(out)
    assert not [v for v in ("김서윤", "서윤", "1234-5678", "9999-8888", "example.com", "박도현") if v in left]
    assert {e.text for e in result.confirmed} == {"김서윤", "010-1234-5678"}
    assert any("not shown on screen" in w for w in result.warnings)


def test_only_chosen_levels_are_masked():
    data = make_zip({"word/document.xml": f"<w:document {W}><w:p><w:r><w:t>성명: 김서윤, 주민번호 900101-2345678</w:t></w:r></w:p></w:document>"})
    text = read_bytes(masked(data, ".docx", levels=(1,))[1], ".docx").text
    assert text == "성명: 김서윤, 주민번호 [주민등록번호]"


# ── Excel ──

def workbook(**more):
    cells = """<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="C1" t="s"><v>2</v></c></row>
<row r="2"><c r="A2" s="4" t="s"><v>3</v></c><c r="B2"><v>11012345678901</v></c><c r="C2"><v>35000000</v></c></row>
<row r="3"><c r="A3" t="s"><v>4</v></c><c r="B3"><f t="shared" ref="B3:B4" si="0">B2+1</f><v>11012345678902</v></c><c r="C3"><v>12000000</v></c></row>
<row r="4"><c r="A4" t="s"><v>5</v></c><c r="B4"><f t="shared" si="0"/><v>5</v></c><c r="C4"><f>SUM(C2:C3)</f><v>1</v></c></row>
<row r="6"><c r="A6" t="str"><f>IF(A2="김서윤",'김서윤'!A1,"")</f><v>확인</v></c></row>"""
    strings = ["고객명", "계좌번호", "대출잔액", "김서윤", "박도현", "비고", "지운 칸의 려현영"]
    files = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/xl/calcChain.xml" ContentType="x"/><Override PartName="/xl/workbook.xml" ContentType="y"/></Types>',
        "xl/workbook.xml": f'<workbook {S}><sheets><sheet name="명단" sheetId="1" r:id="rId1"/><sheet name="김서윤" sheetId="2" r:id="rId2"/></sheets><definedNames><definedName name="n">\'김서윤\'!$A$1</definedName></definedNames></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{RELS}"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Target="worksheets/sheet2.xml"/><Relationship Id="rId3" Target="calcChain.xml"/></Relationships>',
        "xl/worksheets/sheet1.xml": f"<worksheet {S}><sheetData>{cells}</sheetData><headerFooter><oddHeader>&amp;L김서윤</oddHeader></headerFooter></worksheet>",
        "xl/worksheets/sheet2.xml": f'<worksheet {S}><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>비어 있음</t></is></c></row></sheetData></worksheet>',
        "xl/sharedStrings.xml": f"<sst {S}>" + "".join(f"<si><t>{x}</t></si>" for x in strings) + "</sst>",
        "xl/calcChain.xml": "<calcChain/>",
        "xl/pivotCache/pivotCacheDefinition1.xml": f'<pivotCacheDefinition {S} r:id="rId1" refreshedBy="박도현"><cacheFields><cacheField name="고객명"><sharedItems><s v="김서윤"/><s v="박도현"/></sharedItems></cacheField><cacheField name="계좌번호"><sharedItems><n v="11012345678901"/><n v="35000000"/><n v="7"/></sharedItems></cacheField></cacheFields></pivotCacheDefinition>',
        "xl/pivotCache/_rels/pivotCacheDefinition1.xml.rels": f'<Relationships xmlns="{RELS}"><Relationship Id="rId1" Target="pivotCacheRecords1.xml"/></Relationships>',
        "xl/pivotCache/pivotCacheRecords1.xml": '<pivotCacheRecords><r><s v="김서윤"/></r></pivotCacheRecords>',
    }
    return make_zip({**files, **more})


def test_xlsx_values_are_gone_from_every_part():
    result, out = masked(workbook(), ".xlsx")
    left = everything(out)
    assert not [v for v in ("김서윤", "박도현", "려현영", "11012345678901", "11012345678902", "35000000") if v in left]
    z = zipfile.ZipFile(io.BytesIO(out))
    assert "xl/calcChain.xml" not in z.namelist() and "calcChain" not in left
    assert "xl/pivotCache/pivotCacheRecords1.xml" not in z.namelist()
    pivot = z.read("xl/pivotCache/pivotCacheDefinition1.xml").decode()
    assert "r:id" not in pivot and 'saveData="0"' in pivot and 'refreshOnLoad="1"' in pivot and '<n v="7"/>' in pivot
    sheet = z.read("xl/worksheets/sheet1.xml").decode()
    assert '<c r="A2" s="4" t="inlineStr"><is><t xml:space="preserve">[이름]</t></is></c>' in sheet
    assert "<f>IF(A2=" in sheet and 't="shared"' not in sheet  # a shared formula whose base cell was masked keeps only its values


def test_xlsx_sheet_names_stay_valid_and_formulas_follow():
    _, out = masked(workbook(), ".xlsx")
    z = zipfile.ZipFile(io.BytesIO(out))
    name = re.search(r'<sheet name="([^"]*)" sheetId="2"', z.read("xl/workbook.xml").decode())[1]
    assert name and not re.search(r"[\[\]:*?/\\]", name)
    assert f"'{name}'!$A$1" in z.read("xl/workbook.xml").decode() and f"'{name}'!A1" in z.read("xl/worksheets/sheet1.xml").decode()


def test_real_workbook_opens_with_openpyxl(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    from datetime import date
    book = openpyxl.Workbook()
    book.properties.creator = "박도현"
    book.active.append(["고객명", "생년월일", "계좌번호", "메모"])
    book.active.append(["려현영", date(1990, 1, 2), 11012345678901])
    book.active["A1"].font = openpyxl.styles.Font(bold=True)
    book.active["A2"].comment = openpyxl.comments.Comment("려현영 통화", "박도현")
    book.save(tmp_path / "a.xlsx")
    redact_file(tmp_path / "a.xlsx", tmp_path / "b.xlsx")
    new = openpyxl.load_workbook(tmp_path / "b.xlsx")
    assert [c.value for c in new.active[2]][:3] == ["[이름]", "[생년월일]", "[계좌번호]"]
    assert new.active["A1"].font.bold and new.active["A1"].value == "고객명"
    assert not [v for v in ("려현영", "박도현", "11012345678901") if v in everything((tmp_path / "b.xlsx").read_bytes())]


# ── PowerPoint, HWPX ──

def test_pptx_chart_cache_and_comment_authors():
    a = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    c = 'xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"'
    _, out = masked(make_zip({
        "ppt/slides/slide1.xml": f"<p {a}><a:p><a:r><a:t>성명: 김서윤</a:t></a:r></a:p></p>",
        "ppt/charts/chart1.xml": f"<c:chart {c}><c:cat><c:strCache><c:pt idx=\"0\"><c:v>김서윤</c:v></c:pt></c:strCache></c:cat><c:val><c:numCache><c:pt><c:v>12</c:v></c:pt></c:numCache></c:val></c:chart>",
        "ppt/commentAuthors.xml": '<l><cmAuthor id="0" name="박도현" initials="박"/></l>'}), ".pptx")
    left = everything(out)
    assert "김서윤" not in left and "박도현" not in left and "<c:v>12</c:v>" in left


def test_hwpx_layout_preview_and_order():
    hp = 'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph"'
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/hwp+zip", zipfile.ZIP_STORED)
        z.writestr("Contents/section0.xml", f"<s {hp}><hp:p><hp:run><hp:t>성명: 김서윤</hp:t></hp:run><hp:linesegarray><hp:lineseg/></hp:linesegarray></hp:p>"
                                            "<hp:p><hp:run><hp:t>안내</hp:t></hp:run><hp:linesegarray><hp:lineseg/></hp:linesegarray></hp:p></s>")
        z.writestr("Contents/content.hpf", '<p xmlns:opf="u"><opf:title>김서윤 신청서</opf:title><opf:meta name="creator">박도현</opf:meta></p>')
        z.writestr("Preview/PrvText.txt", "성명: 김서윤")
        z.writestr("Preview/PrvImage.png", b"picture")
    _, out = masked(b.getvalue(), ".hwpx")
    z = zipfile.ZipFile(io.BytesIO(out))
    assert z.infolist()[0].filename == "mimetype" and z.infolist()[0].compress_type == zipfile.ZIP_STORED
    assert z.read("Contents/section0.xml").count(b"linesegarray") == 2  # only those of unchanged paragraphs are left
    assert not [v for v in ("김서윤", "박도현") if v in everything(out)] and z.read("Preview/PrvImage.png") != b"picture"


# ── PDF ──

def test_pdf_hidden_layers_stay_hidden(tmp_path):
    pdfium = pytest.importorskip("pypdfium2")
    f, g = tmp_path / "a.pdf", tmp_path / "b.pdf"
    hidden = "Interest rates may change) Tj ET /OC /L BDC 0 0 300 300 re f EMC BT ("
    f.write_bytes(make_pdf(hidden, "Name: John Carter, SSN 219-09-9999, thank you", catalog="/OCProperties<</OCGs[7 0 R]/D<</OFF[7 0 R]>>>>",
                           resources="/Properties<</L 7 0 R>>", extra=["<</Type/OCG/Name(L)>>"]))
    redact_file(f, g, country="us")
    for name in (f, g):
        picture = pdfium.PdfDocument(name)[0].render(scale=1)
        assert picture.buffer[600 * picture.stride + 100 * picture.n_channels] == 255


def test_pdf_page_drawn_in_strips_has_no_seams():
    pdfium = pytest.importorskip("pypdfium2")
    from finpii.redact import _draw
    lines = " ".join(f"{n} 0 m {600 - n} 792 l S" for n in range(0, 600, 7))
    pdf = pdfium.PdfDocument(make_pdf(f"Interest rates) Tj ET {lines} BT ("))
    whole, strips = pdf[0].render(scale=2), _draw(pdfium, pdf, pdf[0], 2, band=100)
    assert (whole.width, whole.height) == (strips.width, strips.height)
    row = whole.width * 3
    different = sum(abs(a - b) > 60 for y in range(whole.height)
                    for a, b in zip(whole.buffer[y * whole.stride:y * whole.stride + row], strips.buffer[y * strips.stride:y * strips.stride + row]))
    assert different < row * whole.height * 0.0005


def test_pdf_masks_the_value_and_keeps_other_pages(tmp_path):
    pdfium = pytest.importorskip("pypdfium2")
    f, g = tmp_path / "a.pdf", tmp_path / "b.pdf"
    f.write_bytes(make_pdf("Name: John Carter, SSN 219-09-9999, thank you", "Interest rates may change."))
    before = f.read_bytes()
    result = redact_file(f, g, country="us")
    assert f.read_bytes() == before
    assert read_file(g).text.strip() == "Interest rates may change."
    assert result.text == read_file(f).text and any("pictures" in w for w in result.warnings)
    page = pdfium.PdfDocument(g)[0]
    assert page.get_size() == (612, 792)
    bitmap = page.render(scale=1, grayscale=True)
    row = [bytes(bitmap.buffer)[y * bitmap.stride:y * bitmap.stride + bitmap.width] for y in range(bitmap.height)][792 - 704]
    black = [x for x, v in enumerate(row) if v < 10]
    widths = {n: sum(1 for x in black if a <= x < b) for n, a, b in (("이름", 86, 145), ("번호", 180, 250), ("뒤", 262, 320))}
    assert widths["이름"] > 50 and widths["번호"] > 60 and widths["뒤"] < 30


# ── Text ──

@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp949", "utf-16"])
def test_text_keeps_its_encoding_and_line_ends(encoding):
    _, out = masked("이름,연락처\r\n김서윤,010-1234-5678\r\n".encode(encoding), ".csv")
    assert out == "이름,연락처\r\n[이름],[전화번호]\r\n".encode(encoding)


def test_json_stays_valid_and_reads_escaped_korean():
    data = json.dumps({"성명": "김서윤", "계좌번호": 11012345678901, "메모": "줄\n\"인용\" 김서윤", "n": [1, 2.5]}).encode()
    assert b"\\uae40" in data
    _, out = masked(data, ".json")
    new = json.loads(out)
    assert new["계좌번호"] == "[계좌번호]" and new["n"] == [1, 2.5] and new["메모"] == '줄\n"인용" [이름]' and "김서윤" not in str(new)


def test_html_text_links_and_attributes():
    source = '<p class="a">성명: <b>김&nbsp;서윤</b> 연락처 010-<i>1234</i>-5678</p><!-- 담당 010-9999-8888 --><a href="mailto:a.b@example.com">메일</a><input value="010-2222-3333">'
    _, out = masked(source.encode(), ".html")
    text = out.decode()
    assert '<p class="a">' in text and "메일</a>" in text and "<i>" in text
    assert not [v for v in ("1234", "9999", "example.com", "2222") if v in text]


# ── Safeguards ──

def test_never_overwrites(tmp_path):
    f, g = tmp_path / "a.txt", tmp_path / "b.txt"
    f.write_text("성명: 김서윤", encoding="utf-8")
    with pytest.raises(FileExistsError):
        redact_file(f, f, overwrite=True)
    g.write_text("남의 파일", encoding="utf-8")
    with pytest.raises(FileExistsError):
        redact_file(f, g)
    redact_file(f, g, overwrite=True)
    assert g.read_text(encoding="utf-8") == "성명: [이름]" and f.read_text(encoding="utf-8") == "성명: 김서윤"
    with pytest.raises(ValueError):
        redact_file(f, tmp_path / "b.docx")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.txt", "b.txt"]


def test_nothing_is_saved_when_a_value_is_left(tmp_path, monkeypatch):
    f, g = tmp_path / "a.docx", tmp_path / "b.docx"
    f.write_bytes(make_zip(DOCX))
    monkeypatch.setattr(_Office, "_rest", lambda self: setattr(self, "gone", set()))
    with pytest.raises(RedactionError):
        redact_file(f, g)
    assert not g.exists()


@pytest.mark.parametrize("suffix", [".hwp", ".eml", ".png"])
def test_formats_that_cannot_be_masked_say_so(suffix):
    with pytest.raises(UnsupportedFile):
        masked(b"\xd0\xcf\x11\xe0abc" if suffix == ".hwp" else b"Subject: a\n\nb", suffix)


def test_exploding_workbook_is_refused():
    row = "".join(f'<c t="s"><v>0</v></c>' for _ in range(4000))
    data = workbook(**{"xl/sharedStrings.xml": f"<sst {S}><si><t>{'가' * 100_000}</t></si></sst>", "xl/worksheets/sheet1.xml": f"<worksheet {S}><sheetData><row>{row}</row></sheetData></worksheet>"})
    with pytest.raises(UnsupportedFile):
        read_bytes(data, ".xlsx")


def test_same_entities_as_scan_file(tmp_path):
    f = tmp_path / "a.xlsx"
    f.write_bytes(workbook())
    assert [(e.type, e.text) for e in redact_file(f, tmp_path / "b.xlsx").entities] == [(e.type, e.text) for e in scan_file(f).entities]


def test_cli_output(tmp_path, capsys):
    f, g = tmp_path / "a.txt", tmp_path / "b.txt"
    f.write_text("성명: 김서윤", encoding="utf-8")
    assert main([str(f), "-o", str(g)]) == 0
    assert "Saved: " in capsys.readouterr().out and g.read_text(encoding="utf-8") == "성명: [이름]"
    with pytest.raises(SystemExit):
        main([str(f), "-o", str(g)])


def test_titles_and_totals_are_not_names():
    from finpii import scan
    assert not scan("고객명\t생년월일\t계좌번호").entities
    assert {e.text for e in scan("고객명\t연락처\t대출금액\t메모\n려현영\t010-1234-5678\n합계").entities} == {"려현영", "010-1234-5678"}
    assert "합계" not in {e.text for e in scan("고객명\t대출금액\n려현영\t35000000\n합계\t35000000").entities}
