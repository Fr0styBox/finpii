"""Extracting text from files. All values are made up."""
import io
import struct
import zipfile
import zlib

import pytest

from finpii import UnsupportedFile, read_file, scan_file
from finpii.cli import main
from finpii.files import _hwp_section, read_bytes

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def make_zip(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for name, content in files.items():
            z.writestr(name, content)
    return b.getvalue()


def make_pdf(*pages, catalog="", resources="", extra=()):
    """A minimal PDF without embedded fonts. None is a page without text."""
    objects = [f"<</Type/Catalog/Pages 2 0 R{catalog}>>", ""]
    kids = []
    for text in pages:
        n = len(objects) + 1
        kids.append(f"{n} 0 R")
        stream = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET" if text else ""
        objects += [f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents {n + 1} 0 R/Resources<<{resources}/Font<</F1<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>>>",
                    f"<</Length {len(stream)}>>stream\n{stream}\nendstream"]
    objects[1] = f"<</Type/Pages/Kids[{' '.join(kids)}]/Count {len(kids)}>>"
    objects += extra
    out, offsets = "%PDF-1.4\n", []
    for i, o in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj{o}endobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010} 00000 n \n" for o in offsets)
    return (out + f"trailer<</Size {len(objects) + 1}/Root 1 0 R>>\nstartxref\n{xref}\n%%EOF").encode()


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp949", "utf-16"])
def test_text_encodings(encoding):
    assert read_bytes("성명: 김민수".encode(encoding), ".txt").text == "성명: 김민수"


def test_docx_paragraphs_and_tables(tmp_path):
    f = tmp_path / "a.docx"
    f.write_bytes(make_zip({"word/document.xml": f"""<w:document {W}><w:body><w:p><w:r><w:t>성명: 김</w:t></w:r><w:r><w:t>민수</w:t></w:r></w:p>
        <w:tbl><w:tr><w:tc><w:p><w:r><w:t>연락처</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>010-1234-5678</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>""",
                             "word/header1.xml": f"<w:hdr {W}><w:p><w:r><w:t>머리말</w:t></w:r></w:p></w:hdr>", "word/media/a.png": "x"}))
    d = read_file(f)
    assert d.text == "성명: 김민수\n연락처\t010-1234-5678\n머리말"
    assert "pictures was not read (1 found)" in d.warnings[0]
    assert {e.text for e in scan_file(f).confirmed} == {"김민수", "010-1234-5678"}


def test_xlsx_dates_long_numbers_and_columns(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    from datetime import date
    book = openpyxl.Workbook()
    book.active.append(["고객명", "지점명", "생년월일", "계좌번호"])
    book.active.append(["려현영", "강남", date(1990, 1, 2), 11012345678901])
    book.create_sheet("둘째").append(["메일", "a@example.com"])
    f = tmp_path / "a.xlsx"
    book.save(f)
    r = scan_file(f)
    assert {(e.type, e.text) for e in r.confirmed} == {
        ("PERSON", "려현영"), ("BIRTH_DATE", "1990-01-02"), ("ACCOUNT", "11012345678901"), ("EMAIL", "a@example.com")}


def test_pptx_and_hwpx():
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    slide = f'<p xmlns:a="{a}"><a:p><a:r><a:t>%s</a:t></a:r></a:p></p>'
    assert read_bytes(make_zip({f"ppt/slides/slide{i}.xml": slide % i for i in (10, 2, 1)}), ".pptx").text == "1\n\n2\n\n10"
    hp = "http://www.hancom.co.kr/hwpml/2011/paragraph"
    assert read_bytes(make_zip({"Contents/section0.xml": f'<s xmlns:hp="{hp}"><hp:p><hp:run><hp:t>성명: 김민수</hp:t></hp:run></hp:p></s>'}), ".hwpx").text == "성명: 김민수"


def test_hwp_section_text_and_table():
    def record(tag, level, body):
        return struct.pack("<I", tag | level << 10 | len(body) << 20) + body

    def text(s):
        return s.encode("utf-16-le")

    def cell(col, row):
        return record(72, 2, struct.pack("<HIHHH", 1, 0, 0, col, row))

    raw = record(67, 1, text("신청서\r"))
    raw += cell(0, 0) + record(67, 3, text("성명\r")) + cell(1, 0) + record(67, 3, text("김민수\r"))
    raw += cell(0, 1) + record(67, 3, text("연락처\r")) + cell(1, 1) + record(67, 3, text("010\r"))
    raw += record(67, 1, struct.pack("<8H", 11, 0, 0, 0, 0, 0, 0, 11) + text("끝\r"))
    assert _hwp_section(raw) == "신청서\n성명\t김민수\n연락처\t010\n끝"
    assert zlib.decompress(zlib.compress(raw)) == raw


def test_pdf_text_and_scanned_page_warning(tmp_path):
    pytest.importorskip("pypdfium2")
    f = tmp_path / "a.pdf"
    f.write_bytes(make_pdf("Name: John Carter, SSN 219-09-9999", None))
    r = scan_file(f, country="us")
    assert {e.type for e in r.confirmed} == {"PERSON", "SSN"}
    assert "page 2." in r.warnings[0]


def test_html_and_email():
    assert read_bytes(b"<style>x</style><p>Name: John Carter</p><table><tr><td>a</td><td>b</td></tr></table>", ".html").text.split("\n") == ["", "Name: John Carter", "", "a\tb"]
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"], m["Subject"] = "a@example.com", "안내"
    m.set_content("본문")
    m.add_attachment("성명: 김민수".encode("cp949"), maintype="text", subtype="plain", filename="b.txt")
    m.add_attachment(b"x", maintype="image", subtype="png", filename="c.png")
    d = read_bytes(m.as_bytes(), ".eml")
    assert "본문" in d.text and "성명: 김민수" in d.text and "c.png" in d.warnings[0]


@pytest.mark.parametrize("data, suffix", [
    (b"\x89PNG\x00\x01", ".png"), (b"not a zip", ".docx"), (make_zip({"a": "b"}), ".xlsx"), (b"\xd0\xcf\x11\xe0abc", ".xls"),
    (b"\xd0\xcf\x11\xe0abc", ".xlsx"), (b"%PDF-1.4 broken", ".pdf"), (b"\xd0\xcf\x11\xe0abc", ".hwp"), (b"a\x00b\xff", ".txt"),
    (make_zip({"word/document.xml": '<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'}), ".docx"),
])
def test_unreadable_files_raise_a_clear_error(data, suffix):
    with pytest.raises(UnsupportedFile):
        read_bytes(data, suffix)


def test_cli_reports_unsupported_file(tmp_path):
    f = tmp_path / "a.png"
    f.write_bytes(b"\x89PNG")
    with pytest.raises(SystemExit) as e:
        main([str(f)])
    assert e.value.code == 2
