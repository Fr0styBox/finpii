"""문서 파일에서 텍스트를 뽑는다.

추가 패키지 없이: 텍스트류(txt, csv, md, json, xml, html, eml ...), docx, xlsx, pptx, hwpx
``pip install "finpii[files]"``이 필요: pdf(pypdfium2), hwp(olefile)
서식과 그림은 버린다. 스캔한 PDF나 그림 속 글자는 읽지 못하며, 그럴 때는 경고를 남긴다.
"""
from __future__ import annotations

import ctypes
import io
import json
import re
import struct
import threading
import zipfile
import zlib
from datetime import datetime, timedelta
from email import message_from_bytes, policy
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import NamedTuple
from xml.etree import ElementTree

MAX_UNPACKED = 300 * 1024 * 1024  # 압축을 푼 크기의 한계 (압축 폭탄 방지)


class Document(NamedTuple):
    text: str
    warnings: list[str]


# (글자, 자리). 자리는 그 글자가 파일의 어디에 적혀 있는지이고, 줄바꿈처럼 읽으면서 넣은 글자는 None이다.
# 가린 파일을 저장할 때(redact.py) 이 자리를 고친다. zip+XML은 (파트 이름, 요소, 종류), HTML은 (시작, 끝).
Piece = tuple[str, "tuple | None"]


def _text(pieces: list[Piece]) -> str:
    # 엑셀은 긴 글자 하나를 수많은 칸이 함께 쓸 수 있어, 작은 파일도 엄청나게 불어날 수 있다.
    if sum(len(p[0]) for p in pieces) > MAX_UNPACKED:
        raise UnsupportedFile("압축을 푼 크기가 너무 큽니다")
    return "".join(p[0] for p in pieces)


class UnsupportedFile(ValueError):
    """읽을 수 없는 형식이거나, 필요한 패키지가 없거나, 파일이 손상되었거나 암호가 걸려 있다."""


TEXT_TYPES = {".txt", ".md", ".log", ".json", ".jsonl", ".xml", ".yaml", ".yml", ".sql", ".ini", ".conf", ".csv", ".tsv", ""}
SUPPORTED = TEXT_TYPES | {".html", ".htm", ".eml", ".docx", ".xlsx", ".xlsm", ".pptx", ".hwpx", ".hwp", ".pdf"}


def read_file(path: str | Path) -> Document:
    path = Path(path)
    return read_bytes(path.read_bytes(), path.suffix)


def read_bytes(data: bytes, suffix: str) -> Document:
    """suffix는 '.pdf' 같은 확장자. 내용이 확장자와 다르면 내용을 따른다."""
    suffix = _sniff(data, suffix.lower())
    try:
        reader = _READERS.get(suffix)
        if reader:
            text, warnings = reader(data)
            if not text.strip() and not warnings:
                warnings = ["파일에서 글자를 찾지 못했습니다"]
            return Document(text, warnings)
        if suffix in TEXT_TYPES:
            return Document(plain_text(decode(data), suffix), [])
    except UnsupportedFile:
        raise
    except (zipfile.BadZipFile, ElementTree.ParseError, KeyError, IndexError, struct.error, zlib.error, OSError, ValueError, RuntimeError) as e:
        raise UnsupportedFile(f"{suffix} 파일을 읽지 못했습니다. 손상되었거나 암호가 걸려 있을 수 있습니다 ({type(e).__name__})") from e
    raise UnsupportedFile(f"지원하지 않는 형식입니다: {suffix} (지원: {', '.join(sorted(s for s in SUPPORTED if s))})")


def _sniff(data: bytes, suffix: str) -> str:
    if data.startswith(b"%PDF"):
        return ".pdf"
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        if suffix != ".hwp" and suffix in (".xls", ".doc", ".ppt"):
            raise UnsupportedFile(f"옛 오피스 형식({suffix})은 지원하지 않습니다. {suffix}x로 저장한 뒤 다시 시도하세요")
        if suffix in (".docx", ".xlsx", ".pptx", ".xlsm"):
            raise UnsupportedFile("암호가 걸린 오피스 문서는 읽을 수 없습니다")
        return ".hwp"
    return suffix


def decode(data: bytes) -> str:
    return decode_as(data)[0]


def decode_as(data: bytes) -> tuple[str, str]:
    """(글자, 인코딩). UTF-8, UTF-16, CP949(EUC-KR) 순으로 시도한다. 영어권 문서에 흔한 CP1252는 마지막에 본다."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16"), "utf-16"
    for encoding in ("utf-8-sig", "cp949", "cp1252"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "\0" in text:
            break
        return text, "utf-8" if encoding == "utf-8-sig" and data[:3] != b"\xef\xbb\xbf" else encoding
    raise UnsupportedFile("텍스트 파일이 아니거나 알 수 없는 인코딩입니다")


def _unescape(m: re.Match) -> str:
    raw = m.group()
    if raw[1] != "u":
        return raw
    c = json.loads(f'"{raw}"')
    return c if ord(c[0]) >= 0xA0 and not "\ud800" <= c[0] <= "\udfff" or len(c) == 1 and ord(c) > 0xFFFF else raw


def plain_text(text: str, suffix: str) -> str:
    r"""JSON의 '\uae40' 같은 표기를 글자로 바꾼다. 뜻이 같은 JSON이다."""
    if suffix in (".json", ".jsonl"):
        return re.sub(r"\\(?:u[dD][89abAB][\da-fA-F]{2}\\u[dD][c-fC-F][\da-fA-F]{2}|u[\da-fA-F]{4}|[^u])", _unescape, text)
    return text


# ── zip + XML 계열 ──────────────────────────────────────

class Package:
    """zip으로 묶은 XML 문서. 읽은 파트를 기억해, 같은 요소를 나중에 고칠 수 있게 한다."""

    def __init__(self, data: bytes):
        self.zip = zipfile.ZipFile(io.BytesIO(data))
        if sum(i.file_size for i in self.zip.infolist()) > MAX_UNPACKED:
            raise UnsupportedFile("압축을 푼 크기가 너무 큽니다")
        self.names = self.zip.namelist()
        self.roots: dict[str, ElementTree.Element] = {}

    def xml(self, name: str) -> ElementTree.Element:
        if name not in self.roots:
            raw = self.zip.read(name)
            plain = raw.replace(b"\0", b"")  # UTF-16으로 적은 선언도 찾는다
            if b"<!DOCTYPE" in plain or b"<!ENTITY" in plain:
                raise UnsupportedFile("문서 안에 허용하지 않는 XML 선언이 있습니다")
            self.roots[name] = ElementTree.fromstring(raw)
        return self.roots[name]


def _tag(e: ElementTree.Element) -> str:
    return e.tag.rsplit("}", 1)[-1] if isinstance(e.tag, str) else ""


def _numbered(names: list[str], pattern: str) -> list[str]:
    found = [(int(m[1]), n) for n in names if (m := re.fullmatch(pattern, n))]
    return [n for _, n in sorted(found)]


def _slots(name: str, e: ElementTree.Element) -> list[Piece]:
    """요소 안의 글자를 적힌 순서대로."""
    out: list[Piece] = [(e.text, (name, e, "text"))] if e.text else []
    for child in e:
        out += _slots(name, child)
        if child.tail:
            out.append((child.tail, (name, child, "tail")))
    return out


def _join(groups: list[list[Piece]], sep: str) -> list[Piece]:
    out: list[Piece] = []
    for i, g in enumerate(groups):
        if i:
            out.append((sep, None))
        out += g
    return out


def _blocks(name: str, root: ElementTree.Element, para: str, row: str, cell: str, text: str, breaks: dict[str, str]) -> list[Piece]:
    """문단은 줄로, 표의 행은 탭으로 나눈 한 줄로 만든다."""
    lines: list[list[Piece]] = []

    def inline(e: ElementTree.Element, out: list[Piece]) -> None:
        for child in e:
            t = _tag(child)
            if t == text:
                out += _slots(name, child)
            elif t in breaks:
                out.append((breaks[t], None))
            elif t == row or t == "tbl":
                walk(child)
            else:
                inline(child, out)

    def walk(e: ElementTree.Element) -> None:
        t = _tag(e)
        if t == para:
            out: list[Piece] = []
            inline(e, out)
            lines.append(out)
        elif t == row:
            cells = []
            for c in e:
                if _tag(c) == cell:
                    mark = len(lines)
                    walk_children(c)
                    cells.append([(s.replace("\t", " "), at) for s, at in _join([x for x in lines[mark:] if _text(x)], " ")])
                    del lines[mark:]
            lines.append(_join(cells, "\t"))
        else:
            walk_children(e)

    def walk_children(e: ElementTree.Element) -> None:
        for child in e:
            walk(child)

    walk(root)
    return _join(lines, "\n")


def docx_pieces(k: Package) -> list[Piece]:
    parts = [n for n in k.names if re.fullmatch(r"word/(?:header\d*|document|footnotes|endnotes|comments|footer\d*)\.xml", n)]
    parts.sort(key=lambda n: (n != "word/document.xml", n))
    if "word/document.xml" not in parts:
        raise UnsupportedFile("워드 문서가 아닙니다")
    return _join([_blocks(n, k.xml(n), "p", "tr", "tc", "t", {"tab": "\t", "br": "\n", "cr": "\n"}) for n in parts], "\n")


def pptx_pieces(k: Package) -> list[Piece]:
    parts = _numbered(k.names, r"ppt/slides/slide(\d+)\.xml") + _numbered(k.names, r"ppt/notesSlides/notesSlide(\d+)\.xml")
    if not parts:
        raise UnsupportedFile("파워포인트 문서가 아닙니다")
    return _join([_blocks(n, k.xml(n), "p", "tr", "tc", "t", {"br": "\n"}) for n in parts], "\n\n")


def hwpx_pieces(k: Package) -> list[Piece]:
    parts = _numbered(k.names, r"Contents/section(\d+)\.xml")
    if not parts:
        raise UnsupportedFile("한글(hwpx) 문서가 아닙니다")
    return _join([_blocks(n, k.xml(n), "p", "tr", "tc", "t", {"tab": "\t", "lineBreak": "\n"}) for n in parts], "\n")


def _picture_warning(names: list[str]) -> list[str]:
    n = sum(bool(re.search(r"(?:media|BinData)/[^/]+\.(?:png|jpe?g|bmp|gif|tiff?)$", x, re.I)) for x in names)
    return [f"그림 {n}개 속의 글자는 읽지 못했습니다"] if n else []


# 엑셀에 내장된 날짜 서식 번호
_DATE_FORMATS = {14, 15, 16, 17, 22, 27, 28, 29, 30, 31, 36, 50, 51, 52, 53, 54, 57, 58}


def sheet_parts(k: Package) -> list[tuple[ElementTree.Element, str]]:
    """(통합 문서의 sheet 요소, 시트 파트 이름)"""
    links = {e.get("Id"): e.get("Target", "") for e in k.xml("xl/_rels/workbook.xml.rels")}
    out = []
    for sheet in (e for e in k.xml("xl/workbook.xml").iter() if _tag(e) == "sheet"):
        rid = next((v for a, v in sheet.attrib.items() if a.endswith("}id")), "")
        target = links.get(rid, "")
        name = target.lstrip("/") if target.startswith("/") else "xl/" + target
        if name in k.names and "worksheets" in name:
            out.append((sheet, name))
    return out


def xlsx_pieces(k: Package) -> list[Piece]:
    names = set(k.names)
    if "xl/workbook.xml" not in names:
        raise UnsupportedFile("엑셀 문서가 아닙니다")
    shared = []
    if "xl/sharedStrings.xml" in names:
        for si in k.xml("xl/sharedStrings.xml"):
            # 한자·일본어 읽기(rPh)는 본문이 아니다.
            shared.append("".join(t.text or "" for part in si if _tag(part) != "rPh" for t in part.iter() if _tag(t) == "t"))
    dates = _date_styles(k.xml("xl/styles.xml")) if "xl/styles.xml" in names else set()
    book = k.xml("xl/workbook.xml")
    base = datetime(1904, 1, 1) if any(_tag(e) == "workbookPr" and e.get("date1904") in ("1", "true") for e in book) else datetime(1899, 12, 30)
    out: list[list[Piece]] = []
    for sheet, name in sheet_parts(k):
        out.append([("[", None), (sheet.get("name", ""), ("xl/workbook.xml", sheet, "sheet")), ("]", None)])
        for row in (e for e in k.xml(name).iter() if _tag(e) == "row"):
            cells: list[Piece] = []
            for c in row:
                col = _column(c.get("r", "")) if c.get("r") else len(cells)
                if col > 16384:
                    raise UnsupportedFile("엑셀 셀 위치가 잘못되었습니다")
                cells += [("", None)] * (col - len(cells))
                cells.append((_cell(c, shared, dates, base).replace("\t", " ").replace("\n", " "), (name, c, "cell")))
            if any(s for s, _ in cells):
                out.append(_join([[c] for c in cells], "\t"))
        out.append([])
    for n in sorted(names):
        if re.fullmatch(r"xl/(?:comments/)?comments?\d*\.xml|xl/threadedComments/.*\.xml", n):
            out += [_slots(n, e) for e in k.xml(n).iter() if _tag(e) in ("comment", "threadedComment")]
    return _join(out, "\n")


PIECES = {".docx": docx_pieces, ".xlsx": xlsx_pieces, ".xlsm": xlsx_pieces, ".pptx": pptx_pieces, ".hwpx": hwpx_pieces}


def _package(suffix: str):
    def read(data: bytes) -> Document:
        k = Package(data)
        with k.zip:
            return Document(_text(PIECES[suffix](k)), _picture_warning(k.names))
    return read


def _date_styles(root: ElementTree.Element) -> set[int]:
    custom = {int(e.get("numFmtId", 0)) for e in root.iter() if _tag(e) == "numFmt"
              and re.search(r"[yd]", re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", e.get("formatCode", "")), re.I)}
    xfs = next((e for e in root if _tag(e) == "cellXfs"), [])
    return {i for i, xf in enumerate(xfs) if int(xf.get("numFmtId", 0)) in _DATE_FORMATS | custom}


def _column(ref: str) -> int:
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + ord(ch.upper()) - 64
    return max(n - 1, 0)


def _cell(c: ElementTree.Element, shared: list[str], dates: set[int], base: datetime) -> str:
    kind = c.get("t", "n")
    if kind == "inlineStr":
        return "".join(t.text or "" for t in c.iter() if _tag(t) == "t")
    value = next((e.text or "" for e in c if _tag(e) == "v"), "")
    if kind == "s":
        return shared[int(value)] if value else ""
    if kind != "n" or not value:
        return value
    number = float(value)
    if int(c.get("s", 0)) in dates and 0 < number < 2958466:
        return (base + timedelta(days=number)).strftime("%Y-%m-%d")
    # 엑셀은 긴 번호를 1.23E+15처럼 저장하기도 한다.
    return str(int(number)) if number.is_integer() and abs(number) < 1e17 else value


# ── PDF, HWP (추가 패키지) ──────────────────────────────

def _need(package: str, kind: str):
    try:
        return __import__(package)
    except ImportError as e:
        raise UnsupportedFile(f'{kind} 파일을 읽으려면 추가 패키지가 필요합니다: pip install "finpii[files]"') from e


# PDFium은 여러 스레드에서 동시에 쓸 수 없다.
_PDF_LOCK = threading.Lock()


def _pdf(data: bytes) -> Document:
    pdfium = _need("pypdfium2", "PDF")
    pages: list[str] = []
    with _PDF_LOCK:
        try:
            pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as e:
            raise UnsupportedFile("PDF를 읽지 못했습니다. 손상되었거나 암호가 걸려 있을 수 있습니다") from e
        try:
            for i in range(len(pdf)):
                page = pdf[i]
                body = page.get_textpage()
                # 줄 끝에서 나뉜 낱말의 하이픈을 PDFium은 U+FFFE로 돌려준다.
                text = body.get_text_range().replace("\r\n", "\n").replace("\ufffe", "-")
                pages.append("\n".join([text, *(line for line, _ in _pdf_notes(pdfium.raw, page))]))
                body.close()
                page.close()
        finally:
            pdf.close()
    return Document("\n\n".join(pages), pdf_warnings(pages))


def pdf_warnings(pages: list[str]) -> list[str]:
    warnings = []
    for note, bad in (("글자를 찾지 못한 쪽이 있습니다({}쪽). 스캔한 문서라면 먼저 글자 인식(OCR)이 필요합니다", [i for i, p in enumerate(pages, 1) if len(p.strip()) < 5]),
                      ("글자가 깨진 쪽이 있습니다({}쪽). 개인정보를 놓쳤을 수 있으니 직접 확인하세요", [i for i, p in enumerate(pages, 1) if _garbled(p)])):
        if bad:
            warnings.append(note.format(", ".join(map(str, bad[:10])) + (" 등" if len(bad) > 10 else "")))
    return warnings


Box = tuple[float, float, float, float]  # 왼쪽, 아래, 오른쪽, 위


def pdf_text(pdfium, pdf) -> tuple[list[str], list[list[Box | None]], list[list[str]]]:
    """쪽마다 (글자, 글자별 위치, 링크 주소). 글자는 _pdf가 읽는 것과 같다."""
    raw, pages, places, links = pdfium.raw, [], [], []
    left, right, bottom, top = (ctypes.c_double() for _ in range(4))
    rect = raw.FS_RECTF()
    for n in range(len(pdf)):
        page = pdf[n]
        body = page.get_textpage()
        chars: list[str] = []
        boxes: list[Box | None] = []
        for i in range(body.count_chars()):
            code = raw.FPDFText_GetUnicode(body, i)
            if code in (0, 13):
                continue
            if raw.FPDFText_GetLooseCharBox(body, i, rect) and rect.right > rect.left and rect.top > rect.bottom:
                box = (rect.left, rect.bottom, rect.right, rect.top)
            elif raw.FPDFText_GetCharBox(body, i, left, right, bottom, top):
                box = (left.value, bottom.value, right.value, top.value)
            else:
                box = None
            for c in "-" if code == 0xFFFE else chr(code) if code < 0x110000 else "\ufffd":
                chars.append(c)
                boxes.append(box)
        for line, at in _pdf_notes(raw, page):
            chars += "\n" + line
            boxes += [None] + [at] * len(line)
        pages.append("".join(chars))
        places.append(boxes)
        links.append([v["URI"] for _, v, _ in _pdf_annotations(raw, page) if v["URI"]])
        body.close()
        page.close()
    return pages, places, links


def _pdf_annotations(raw, page) -> list[tuple[int, dict[str, str], Box]]:
    """(종류, 값, 위치)"""
    out = []
    for i in range(raw.FPDFPage_GetAnnotCount(page)):
        annot = raw.FPDFPage_GetAnnot(page, i)
        if not annot:
            continue
        try:
            values = {}
            for key in ("T", "V", "Contents"):
                size = raw.FPDFAnnot_GetStringValue(annot, key.encode(), None, 0)
                buffer = ctypes.create_string_buffer(size)
                raw.FPDFAnnot_GetStringValue(annot, key.encode(), ctypes.cast(buffer, ctypes.POINTER(raw.FPDF_WCHAR)), size)
                values[key] = buffer.raw[:size].decode("utf-16-le", "replace").rstrip("\0")
            values["URI"] = ""
            link = raw.FPDFAnnot_GetLink(annot)
            action = raw.FPDFLink_GetAction(link) if link else None
            if action:
                size = raw.FPDFAction_GetURIPath(page.pdf, action, None, 0)
                buffer = ctypes.create_string_buffer(size)
                raw.FPDFAction_GetURIPath(page.pdf, action, buffer, size)
                values["URI"] = buffer.raw[:size].rstrip(b"\0").decode("utf-8", "replace")
            rect = raw.FS_RECTF()
            raw.FPDFAnnot_GetRect(annot, rect)
            out.append((raw.FPDFAnnot_GetSubtype(annot), values, (min(rect.left, rect.right), min(rect.bottom, rect.top), max(rect.left, rect.right), max(rect.bottom, rect.top))))
        finally:
            raw.FPDFPage_CloseAnnot(annot)
    return out


def _pdf_notes(raw, page) -> list[tuple[str, Box]]:
    """입력 양식에 적힌 값과 메모. 본문 텍스트에는 나오지 않는다."""
    out = []
    for kind, v, at in _pdf_annotations(raw, page):
        if kind == raw.FPDF_ANNOT_WIDGET and v["V"]:
            out.append((f"{v['T']}: {v['V']}", at))
        elif kind not in (raw.FPDF_ANNOT_WIDGET, raw.FPDF_ANNOT_POPUP) and v["Contents"].strip():
            out.append((v["Contents"].replace("\r\n", "\n").replace("\r", "\n"), at))
    return out


def _garbled(text: str) -> bool:
    """글꼴 정보가 잘못된 PDF에서 나오는 사용자 정의 문자나 대체 문자가 많은지 본다."""
    letters = [c for c in text if not c.isspace()]
    bad = sum(c == "\ufffd" or "\ue000" <= c <= "\uf8ff" or c < " " for c in letters)
    return len(letters) >= 20 and bad / len(letters) > 0.1


# 글자 자리에 들어가는 제어 문자 중 8글자 자리를 차지하는 것
_HWP_WIDE = {1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23}


def _hwp(data: bytes) -> Document:
    olefile = _need("olefile", "HWP")
    if not olefile.isOleFile(io.BytesIO(data)):
        raise UnsupportedFile("한글(hwp) 문서가 아닙니다. 아주 오래된 HWP 3.0 이하는 지원하지 않습니다")
    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        if not ole.exists("FileHeader"):
            raise UnsupportedFile("한글(hwp) 문서가 아닙니다")
        flags = struct.unpack_from("<I", ole.openstream("FileHeader").read(), 36)[0]
        if flags & 2:
            raise UnsupportedFile("암호가 걸린 HWP는 읽을 수 없습니다")
        if flags & 4:
            raise UnsupportedFile("배포용 HWP는 본문이 암호화되어 있어 읽을 수 없습니다")
        sections = sorted((e for e in ole.listdir() if e[0] == "BodyText"), key=lambda e: int(re.sub(r"\D", "", e[1]) or 0))
        out, total = [], 0
        for entry in sections:
            raw = ole.openstream(entry).read()
            if flags & 1:
                d = zlib.decompressobj(-15)
                raw = d.decompress(raw, MAX_UNPACKED - total)
                if d.unconsumed_tail:
                    raise UnsupportedFile("압축을 푼 크기가 너무 큽니다")
            total += len(raw)
            out.append(_hwp_section(raw))
        pictures = [f"BinData/{e[1]}" for e in ole.listdir() if e[0] == "BinData" and len(e) > 1]
    return Document("\n".join(out), _picture_warning(pictures))


def _hwp_section(raw: bytes) -> str:
    """레코드를 차례로 읽는다. 표의 칸은 같은 행끼리 탭으로 잇는다."""
    lines: list[str] = []
    row: int | None = None      # 지금 읽는 표의 행
    row_level = 0
    fresh_cell = False
    pos = 0
    while pos + 4 <= len(raw):
        head = struct.unpack_from("<I", raw, pos)[0]
        tag, level, size = head & 0x3FF, head >> 10 & 0x3FF, head >> 20
        pos += 4
        if size == 0xFFF:
            size = struct.unpack_from("<I", raw, pos)[0]
            pos += 4
        body = raw[pos:pos + size]
        pos += size
        if tag == 72 and len(body) >= 12:  # LIST_HEADER: 표의 칸이면 8바이트 뒤에 열, 행 번호가 있다
            new = struct.unpack_from("<H", body, 10)[0]
            if row is not None and new == row and level == row_level:
                fresh_cell = True
            else:
                fresh_cell = False
                lines.append("")
            row, row_level = new, level
        elif tag == 67:  # PARA_TEXT
            text = _hwp_text(body)
            if row is not None and level >= row_level:
                if not lines:
                    lines.append("")
                lines[-1] += ("\t" if fresh_cell else " " if lines[-1] else "") + text.replace("\n", " ").strip()
                fresh_cell = False
            else:
                row = None
                lines.append(text)
        elif tag == 66 and row is not None and level < row_level:
            row = None
    return "\n".join(lines)


def _hwp_text(body: bytes) -> str:
    out, i, n = [], 0, len(body) // 2
    units = struct.unpack_from(f"<{n}H", body)
    while i < n:
        u = units[i]
        if u in _HWP_WIDE:
            out.append("\t" if u == 9 else "")
            i += 8
            continue
        if u >= 32:
            out.append(struct.pack("<H", u).decode("utf-16-le", "surrogatepass"))
        elif u in (10, 13):
            out.append("\n")
        elif u in (24, 30, 31):
            out.append("-" if u == 24 else " ")
        i += 1
    return "".join(out).encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").strip("\n")


# ── HTML, 이메일 ────────────────────────────────────────

class _HTMLText(HTMLParser):
    _BLOCK = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "article", "option", "title"}

    def __init__(self, source: str):
        super().__init__(convert_charrefs=False)
        self.lines = [0] + [m.end() for m in re.finditer("\n", source)]
        self.out: list[Piece] = []
        self.skip = 0

    def _at(self) -> int:
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def _ends(self, tail) -> bool:
        return not self.out or self.out[-1][0].endswith(tail)

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in self._BLOCK:
            self.out.append(("\n", None))
        elif tag in ("td", "th") and not self._ends("\n"):
            self.out.append(("\t", None))
        if tag == "input" and (value := dict(attrs).get("value")):
            m = re.search(r"""\svalue\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""", self.get_starttag_text() or "", re.I)
            self.out.append((value, (self._at() + m.start(1), self._at() + m.end(1)) if m else None))

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        self._add(data, len(data))

    def handle_entityref(self, name):
        self._reference(f"&{name}")

    def handle_charref(self, name):
        self._reference(f"&#{name}")

    def _reference(self, raw):
        end = self.rawdata[self._at():self._at() + len(raw) + 1].endswith(";")
        self._add(unescape(raw + ";"), len(raw) + end)

    def _add(self, data, size):
        if self.skip:
            return
        data = re.sub(r"\s+", " ", data)
        if data.startswith(" ") and self.out and self._ends(" "):
            data = data[1:]
        if data.strip() or data and not self._ends(("\n", "\t", " ")):
            self.out.append((data, (self._at(), self._at() + size)))


def html_pieces(source: str) -> list[Piece]:
    parser = _HTMLText(source)
    parser.feed(source)
    parser.close()
    return parser.out


def _html_text(source: str) -> str:
    return _text(html_pieces(source))


def _html(data: bytes) -> Document:
    return Document(_html_text(decode(data)), [])


def _eml(data: bytes, depth: int = 0) -> Document:
    message = message_from_bytes(data, policy=policy.default)
    out = [f"{k}: {message[k]}" for k in ("From", "To", "Cc", "Subject", "Date") if message[k]]
    warnings: list[str] = []
    body = message.get_body(("plain", "html"))
    if body is not None:
        content = body.get_content()
        out += ["", _html_text(content) if body.get_content_subtype() == "html" else content]
    for part in message.iter_attachments():
        name = part.get_filename() or "첨부파일"
        suffix = Path(name).suffix.lower()
        payload = part.get_payload(decode=True)
        if payload is None or suffix not in SUPPORTED or not suffix or suffix == ".eml" and depth >= 3:
            warnings.append(f"첨부파일을 읽지 못했습니다: {name}")
            continue
        try:
            inner = _eml(payload, depth + 1) if suffix == ".eml" else read_bytes(payload, suffix)
        except UnsupportedFile as e:
            warnings.append(f"첨부파일을 읽지 못했습니다: {name} ({e})")
            continue
        out += ["", f"[{name}]", inner.text]
        warnings += [f"{name}: {w}" for w in inner.warnings]
    return Document("\n".join(out), warnings)


_READERS = {**{s: _package(s) for s in PIECES}, ".hwp": _hwp, ".pdf": _pdf,
            ".html": _html, ".htm": _html, ".eml": _eml}
