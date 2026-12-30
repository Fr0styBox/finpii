"""Reading emails and saving a masked copy of them. All values are made up."""
import base64
from email import message_from_bytes, policy
from email.message import EmailMessage

import pytest

from finpii import Scanner, UnsupportedFile, redact_file, scan
from finpii.files import read_bytes
from finpii.redact import redact_bytes
from test_redact import DOCX, make_zip, workbook

BODY = "Client name: John Carter\nAccount number 000123456789, balance $18,250\n"
PNG = b"\x89PNG\r\n"


def email(body="Hello", **headers):
    m = EmailMessage()
    for k, v in ({"From": "ops@example.org"} | {k.replace("_", "-"): v for k, v in headers.items()}).items():
        m[k] = v
    m.set_content(body)
    return m


def masked(m, country="us", **options):
    result, out = redact_bytes(Scanner(country).scan, m if isinstance(m, bytes) else m.as_bytes(), ".eml", **options)
    return result, message_from_bytes(out, policy=policy.default), read_bytes(out, ".eml").text, out


def everything(out):
    parts = [p.get_payload(decode=True) or b"" for p in message_from_bytes(out).walk() if not p.is_multipart()]
    return "\n".join(b.decode("utf-8", "replace") for b in [out, *parts])


def test_body_headers_and_both_versions_are_masked():
    m = email(BODY, From='"John Carter" <john.carter@example.com>', To="Mary Wilson <mary@example.org>, ops@example.org", Subject="Loan for John Carter, SSN 219-09-9999")
    m.add_alternative(f'<p>Client name: <b>John</b> Carter</p><p>{BODY[25:]}</p><a href="mailto:john.carter@example.com">x</a><!-- 219-09-9999 -->', subtype="html")
    _, new, text, out = masked(m)
    assert text.startswith("From: [Name] <[Email]>\nTo: [Name] <[Email]>, [Email]\nSubject: Loan for [Name], SSN [Social Security number]\n\n"
                           "Client name: [Name]\nAccount number [Bank account], balance [Assets or balance]")
    html = new.get_body(("html",)).get_content()
    assert "<b>[Name]</b>" in html and "[Bank account]" in html
    left = everything(out)
    assert not [v for v in ("John", "Carter", "Wilson", "example.", "219-09", "000123456789", "18,250") if v in left]


def test_attachments_are_masked_and_named_safely():
    m = email("성명: 김서윤", From="ops@example.org")
    m.add_attachment(make_zip(DOCX), maintype="application", subtype="octet-stream", filename="김서윤 신청서.docx")
    m.add_attachment(workbook(), maintype="application", subtype="octet-stream", filename="a.xlsx")
    m.add_attachment("고객명,전화\n김서윤,010-1234-5678\n".encode("cp949"), maintype="text", subtype="csv", filename="b.csv")
    result, new, text, out = masked(m, "kr")
    files = {p.get_filename(): p.get_payload(decode=True) for p in new.iter_attachments()}
    assert list(files) == ["[이름] 신청서.docx", "a.xlsx", "b.csv"]
    assert files["b.csv"].decode("cp949") == "고객명,전화\n[이름],[전화번호]\n"
    assert "김서윤" not in text + everything(out) + read_bytes(files["[이름] 신청서.docx"], ".docx").text + read_bytes(files["a.xlsx"], ".xlsx").text


def test_what_cannot_be_read_is_removed_and_reported():
    m = email("Hello", X_Customer="219-09-9999", Received="from john.carter@example.com", Message_ID="<john.carter@example.com>")
    m.add_attachment(b"PK\x03\x04 219-09-9999", maintype="application", subtype="zip", filename="John Carter.zip")
    m.add_attachment(PNG, maintype="image", subtype="png", filename="id.png")
    result, new, text, out = masked(m)
    assert "[Attachment removed: [Name].zip]" in text and "[Attachment removed: id.png]" in text
    assert not [v for v in ("219-09", "john.carter", "PNG") if v in everything(out)]
    assert [w for w in result.warnings if "John Carter.zip" in w] and [w for w in result.warnings if "Technical email headers" in w]


def test_pictures_shown_in_the_body_stay():
    m = email("Hello")
    m.add_alternative('<img src="cid:john.carter@example.com">Hello', subtype="html")
    m.get_payload()[1].add_related(PNG, "image", "png", cid="<john.carter@example.com>", filename="logo.png")
    result, new, text, out = masked(m)
    picture = next(p for p in new.walk() if p.get_content_type() == "image/png")
    assert f'cid:{picture["Content-ID"].strip("<>")}"' in new.get_body(("html",)).get_content() and picture.get_payload(decode=True) == PNG
    assert "john.carter" not in everything(out) and any("inside pictures" in w for w in result.warnings)


def test_forwarded_email_is_masked_inside():
    m = email("See below")
    m.add_attachment(email(BODY, From="John Carter <john.carter@example.com>", Subject="Re: loan"))
    assert "John Carter" in read_bytes(m.as_bytes(), ".eml").text
    _, new, text, out = masked(m)
    assert "Subject: Re: loan\n\nClient name: [Name]\nAccount number [Bank account]" in text
    assert next(p for p in new.walk() if p.get_content_type() == "message/rfc822").get_content()["Subject"] == "Re: loan"
    assert "Carter" not in everything(out)


def test_name_in_a_header_is_masked_in_the_signature():
    _, _, text, _ = masked(email("Thanks,\n> Juergen Specht - Sales", From="Juergen Specht <js@example.com>"))
    assert "Juergen" not in text


def test_addresses_that_stay_still_work():
    m = email("주민등록번호: 900101-2345678", From="김서윤 <seoyun@example.com>", To='"Carter, John" <john@example.com>')
    _, new, text, _ = masked(m, "kr", levels=(1,))
    assert [(a.display_name, a.addr_spec) for k in ("From", "To") for a in new[k].addresses] == [("김서윤", "seoyun@example.com"), ("Carter, John", "john@example.com")]
    assert "[주민등록번호]" in text


def test_long_recipient_lists_are_folded():
    _, _, text, out = masked(email("x", To=", ".join(f"Mary Wilson <mary{i}@example.org>" for i in range(200))))
    assert max(map(len, out.split(b"\n"))) < 200 and text.count("[Name]") == 200


@pytest.mark.parametrize("raw, words", [
    (b"From: =?ks_c_5601-1987?B?sei8rcCx?= <a@example.com>\n\nx", "김서윤 <a@example.com>"),
    (b"Subject: =?utf-8?B?6rmA?=\n =?utf-8?B?7ISc7Jyk?=\n\nx", "Subject: 김서윤"),
    (b"Subject: =?utf-8?B?6rmA7I==?= =?utf-8?B?hJzsnKQ=?=\n\nx", "Subject: 김서윤"),  # a letter split over two words
    ("From: 김서윤 <a@example.com>\n\nx".encode("cp949"), "From: 김서윤"),
    (b"From: [broken <a@example.com\n\nx", "[broken"),
    (b"Subject: a\nContent-Type: text/plain; charset=no-such\n\n\xea\xb9\x80\xec\x84\x9c\xec\x9c\xa4", "김서윤"),
    (b"Subject: a\nContent-Type: text/plain; charset=ks_c_5601-1987\n\n" + "성명: 뷁서윤".encode("cp949"), "성명: 뷁서윤"),
])
def test_headers_and_old_code_pages(raw, words):
    assert words in read_bytes(raw, ".eml").text


def test_html_that_says_more_than_the_plain_version_is_read():
    m = email("Please open this email in a browser")
    m.add_alternative("<p>SSN 219-09-9999</p>", subtype="html")
    assert "219-09-9999" in read_bytes(m.as_bytes(), ".eml").text
    same = email("SSN 219-09-9999")
    same.add_alternative("<p>SSN 219-09-9999</p>", subtype="html")
    assert read_bytes(same.as_bytes(), ".eml").text.count("219-09-9999") == 1


def test_damaged_email_is_reported():
    raw = b'Content-Type: multipart/mixed; boundary="x"\n\n--y\n\nSSN 219-09-9999'
    assert any("damaged" in w for w in read_bytes(raw, ".eml").warnings)
    result, _, _, out = masked(raw)
    assert "219-09" not in everything(out) and any("damaged" in w for w in result.warnings)


def test_line_endings_and_command(tmp_path):
    f, g = tmp_path / "a.eml", tmp_path / "b.eml"
    f.write_bytes(email(BODY).as_bytes(policy=policy.SMTP))
    redact_file(f, g, country="us")
    assert b"\n" not in g.read_bytes().replace(b"\r\n", b"") and "John Carter" not in read_bytes(g.read_bytes(), ".eml").text


def test_outlook_files_say_what_to_do():
    with pytest.raises(UnsupportedFile, match="eml"):
        read_bytes(b"\xd0\xcf\x11\xe0", ".msg")


def test_bare_address_in_html_is_masked():
    out = redact_bytes(Scanner("us").scan, b"<p>From: John Carter <john.carter@example.com> wrote</p>", ".html")[1]
    assert b"carter" not in out.lower() and b"wrote</p>" in out


@pytest.mark.parametrize("text", ["고객 이종필 상담", "고객 최갑수 문의", "박병곤 010-1234-5678", "{김성룡 고객 방문}", "고객 봉정임 상담", "담당자 정재엽 과장"])
def test_names_with_less_common_syllables(text):
    assert [e.type for e in scan(text).entities if e.type == "PERSON"] == ["PERSON"]


@pytest.mark.parametrize("text", ["고객 강우량 문의", "고객 강연회 문의", "고객 대상임", "고객 대상임을 안내", "고객 감정임 문의", "고객 봉정임", "피고 에버그린을 상대로"])
def test_ordinary_words_are_not_names(text):
    assert not scan(text).entities


def test_surname_first_in_a_header():
    assert scan('From: "Carter, John" <john@example.com>', country="us").redact() == 'From: "[Name]" <[Email]>'
