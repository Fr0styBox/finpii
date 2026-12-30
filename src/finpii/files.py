"""Extract text from document files.

No extra packages: text files (txt, csv, md, json, xml, html, eml ...), docx, xlsx, pptx, hwpx
Needs ``pip install "finpii[files]"``: pdf (pypdfium2), hwp (olefile)
Layout and pictures are dropped. Text in scanned PDFs and pictures cannot be read; a warning says so.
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
from base64 import b64decode
from binascii import a2b_qp
from datetime import datetime, timedelta
from email import message_from_bytes, policy
from email.message import Message
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import NamedTuple
from xml.etree import ElementTree

MAX_UNPACKED = 300 * 1024 * 1024  # limit on unpacked size (against zip bombs)


class Document(NamedTuple):
    text: str
    warnings: list[str]


# (text, slot). The slot says where in the file the text is written; None for text added while reading, such as line breaks.
# redact.py edits these slots when it saves a masked copy. zip+XML: (part name, element, kind); HTML: (start, end).
Piece = tuple[str, "tuple | None"]


def _text(pieces: list[Piece]) -> str:
    # Many Excel cells can share one long string, so even a small file can grow enormously.
    if sum(len(p[0]) for p in pieces) > MAX_UNPACKED:
        raise UnsupportedFile("The file is too large when unpacked")
    return "".join(p[0] for p in pieces)


class UnsupportedFile(ValueError):
    """The format is not supported, a package is missing, or the file is damaged or password-protected."""


TEXT_TYPES = {".txt", ".md", ".log", ".json", ".jsonl", ".xml", ".yaml", ".yml", ".sql", ".ini", ".conf", ".csv", ".tsv", ""}
SUPPORTED = TEXT_TYPES | {".html", ".htm", ".eml", ".docx", ".xlsx", ".xlsm", ".pptx", ".hwpx", ".hwp", ".pdf"}


def read_file(path: str | Path) -> Document:
    path = Path(path)
    return read_bytes(path.read_bytes(), path.suffix)


def read_bytes(data: bytes, suffix: str) -> Document:
    """suffix is an extension such as '.pdf'. If the content does not match it, the content wins."""
    suffix = _sniff(data, suffix.lower())
    try:
        reader = _READERS.get(suffix)
        if reader:
            text, warnings = reader(data)
            if not text.strip() and not warnings:
                warnings = ["No text was found in this file"]
            return Document(text, warnings)
        if suffix in TEXT_TYPES:
            return Document(plain_text(decode(data), suffix), [])
    except UnsupportedFile:
        raise
    except (zipfile.BadZipFile, ElementTree.ParseError, KeyError, IndexError, struct.error, zlib.error, OSError, ValueError, RuntimeError) as e:
        raise UnsupportedFile(f"Could not read this {suffix} file. It may be damaged or password-protected ({type(e).__name__})") from e
    raise UnsupportedFile(f"Unsupported file type: {suffix} (supported: {', '.join(sorted(s for s in SUPPORTED if s))})")


def _sniff(data: bytes, suffix: str) -> str:
    if data.startswith(b"%PDF"):
        return ".pdf"
    if data.startswith(b"\xd0\xcf\x11\xe0"):
        if suffix != ".hwp" and suffix in (".xls", ".doc", ".ppt"):
            raise UnsupportedFile(f"Old Office files ({suffix}) are not supported. Save the file as {suffix}x and try again")
        if suffix == ".msg":
            raise UnsupportedFile("Outlook files (.msg) are not supported. Save the email as .eml and try again")
        if suffix in (".docx", ".xlsx", ".pptx", ".xlsm"):
            raise UnsupportedFile("Password-protected Office files cannot be read")
        return ".hwp"
    return suffix


def decode(data: bytes) -> str:
    return decode_as(data)[0]


def decode_as(data: bytes) -> tuple[str, str]:
    """(text, encoding). Tries UTF-8, UTF-16, then CP949 (EUC-KR). CP1252, common in English documents, comes last."""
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
    raise UnsupportedFile("This is not a text file, or its encoding is unknown")


def _unescape(m: re.Match) -> str:
    raw = m.group()
    if raw[1] != "u":
        return raw
    c = json.loads(f'"{raw}"')
    return c if ord(c[0]) >= 0xA0 and not "\ud800" <= c[0] <= "\udfff" or len(c) == 1 and (ord(c) > 0xFFFF or " " <= c <= "~" and c not in '"\\<>&') else raw


def plain_text(text: str, suffix: str) -> str:
    r"""Turn escapes such as '\uae40' in JSON into characters. The JSON means the same."""
    if suffix in (".json", ".jsonl"):
        return re.sub(r"\\(?:u[dD][89abAB][\da-fA-F]{2}\\u[dD][c-fC-F][\da-fA-F]{2}|u[\da-fA-F]{4}|[^u])", _unescape, text)
    return text


# ── zip + XML formats ───────────────────────────────────

class Package:
    """An XML document packed in a zip. Remembers the parts it has read so that the same elements can be edited later."""

    def __init__(self, data: bytes):
        self.zip = zipfile.ZipFile(io.BytesIO(data))
        if sum(i.file_size for i in self.zip.infolist()) > MAX_UNPACKED:
            raise UnsupportedFile("The file is too large when unpacked")
        self.names = self.zip.namelist()
        self.roots: dict[str, ElementTree.Element] = {}

    def xml(self, name: str) -> ElementTree.Element:
        if name not in self.roots:
            raw = self.zip.read(name)
            plain = raw.replace(b"\0", b"")  # also catches declarations written in UTF-16
            if b"<!DOCTYPE" in plain or b"<!ENTITY" in plain:
                raise UnsupportedFile("The document contains an XML declaration that is not allowed")
            self.roots[name] = ElementTree.fromstring(raw)
        return self.roots[name]


def _tag(e: ElementTree.Element) -> str:
    return e.tag.rsplit("}", 1)[-1] if isinstance(e.tag, str) else ""


def _numbered(names: list[str], pattern: str) -> list[str]:
    found = [(int(m[1]), n) for n in names if (m := re.fullmatch(pattern, n))]
    return [n for _, n in sorted(found)]


def _slots(name: str, e: ElementTree.Element) -> list[Piece]:
    """The text inside an element, in document order."""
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
    """Paragraphs become lines; a table row becomes one line with tabs between cells."""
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
        raise UnsupportedFile("This is not a Word document")
    return _join([_blocks(n, k.xml(n), "p", "tr", "tc", "t", {"tab": "\t", "br": "\n", "cr": "\n"}) for n in parts], "\n")


def pptx_pieces(k: Package) -> list[Piece]:
    parts = _numbered(k.names, r"ppt/slides/slide(\d+)\.xml") + _numbered(k.names, r"ppt/notesSlides/notesSlide(\d+)\.xml")
    if not parts:
        raise UnsupportedFile("This is not a PowerPoint document")
    return _join([_blocks(n, k.xml(n), "p", "tr", "tc", "t", {"br": "\n"}) for n in parts], "\n\n")


def hwpx_pieces(k: Package) -> list[Piece]:
    parts = _numbered(k.names, r"Contents/section(\d+)\.xml")
    if not parts:
        raise UnsupportedFile("This is not an HWPX document")
    return _join([_blocks(n, k.xml(n), "p", "tr", "tc", "t", {"tab": "\t", "lineBreak": "\n"}) for n in parts], "\n")


def _picture_warning(names: list[str]) -> list[str]:
    n = sum(bool(re.search(r"(?:media|BinData)/[^/]+\.(?:png|jpe?g|bmp|gif|tiff?)$", x, re.I)) for x in names)
    return [f"Text inside pictures was not read ({n} found)"] if n else []


# numbers of Excel's built-in date formats
_DATE_FORMATS = {14, 15, 16, 17, 22, 27, 28, 29, 30, 31, 36, 50, 51, 52, 53, 54, 57, 58}


def sheet_parts(k: Package) -> list[tuple[ElementTree.Element, str]]:
    """(sheet element in the workbook, name of the sheet part)"""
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
        raise UnsupportedFile("This is not an Excel workbook")
    shared = []
    if "xl/sharedStrings.xml" in names:
        for si in k.xml("xl/sharedStrings.xml"):
            # Phonetic guides (rPh) are not part of the text.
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
                    raise UnsupportedFile("The workbook has an invalid cell reference")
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


OPERAND = r'(?:"(?:[^"]|"")*"|\d+(?:\.\d+)?)'
CHAIN = re.compile(rf'(?<![\w.$"]){OPERAND}(?:\s*&\s*{OPERAND})*(?![\w."(!])')


def literal(formula: str) -> str | None:
    """The result of a formula made only of fixed text and numbers, such as "SSN: "&"218-57-4812". None for any other formula."""
    formula = formula.strip().removeprefix("=").strip()
    if not CHAIN.fullmatch(formula):
        return None
    return "".join(p[1:-1].replace('""', '"') if p[0] == '"' else p for p in re.findall(OPERAND, formula))


def _cell(c: ElementTree.Element, shared: list[str], dates: set[int], base: datetime) -> str:
    kind = c.get("t", "n")
    if kind == "inlineStr":
        return "".join(t.text or "" for t in c.iter() if _tag(t) == "t")
    value = next((e.text or "" for e in c if _tag(e) == "v"), "")
    if not value:
        # Files written by programs often have formulas without a stored result.
        return literal(next((e.text or "" for e in c if _tag(e) == "f"), "")) or ""
    if kind == "s":
        return shared[int(value)] if value else ""
    if kind != "n" or not value:
        return value
    number = float(value)
    if int(c.get("s", 0)) in dates and 0 < number < 2958466:
        return (base + timedelta(days=number)).strftime("%Y-%m-%d")
    # Excel sometimes stores long numbers as 1.23E+15.
    return str(int(number)) if number.is_integer() and abs(number) < 1e17 else value


# ── PDF and HWP (extra packages) ────────────────────────

def _need(package: str, kind: str):
    try:
        return __import__(package)
    except ImportError as e:
        raise UnsupportedFile(f'Reading {kind} files needs extra packages: pip install "finpii[files]"') from e


# PDFium cannot be used from several threads at once.
_PDF_LOCK = threading.Lock()


def _pdf(data: bytes) -> Document:
    pdfium = _need("pypdfium2", "PDF")
    pages: list[str] = []
    with _PDF_LOCK:
        try:
            pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as e:
            raise UnsupportedFile("Could not read this PDF. It may be damaged or password-protected") from e
        try:
            start_forms(pdfium, pdf)
            for i in range(len(pdf)):
                page = pdf[i]
                body = page.get_textpage()
                # PDFium returns U+FFFE for the hyphen of a word split at the end of a line.
                text = body.get_text_range().replace("\r\n", "\n").replace("\ufffe", "-")
                pages.append("\n".join([text, *(line for line, _ in _pdf_notes(pdfium.raw, page))]))
                body.close()
                page.close()
        finally:
            pdf.close()
    return Document("\n\n".join(pages), pdf_warnings(pages))


def start_forms(pdfium, pdf) -> bool:
    """Needed to read values that a form box takes from its parent field. Returns False for XFA forms, which PDFium cannot load."""
    if pdf.get_formtype() in (pdfium.raw.FORMTYPE_XFA_FULL, pdfium.raw.FORMTYPE_XFA_FOREGROUND):
        return False
    pdf.init_forms()
    return True


def pdf_warnings(pages: list[str]) -> list[str]:
    warnings = []
    for note, bad in (("No text was found on page {}. If these are scans, run OCR first", [i for i, p in enumerate(pages, 1) if len(p.strip()) < 5]),
                      ("The text on page {} is garbled. Personal data may have been missed, so check it yourself", [i for i, p in enumerate(pages, 1) if _garbled(p)])):
        if bad:
            warnings.append(note.format(", ".join(map(str, bad[:10])) + (" and more" if len(bad) > 10 else "")))
    return warnings


Box = tuple[float, float, float, float]  # left, bottom, right, top


def pdf_text(pdfium, pdf) -> tuple[list[str], list[list[Box | None]], list[list[str]]]:
    """For each page: (text, a box for each character, link addresses). The text is the same as what _pdf reads."""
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
    """(kind, value, position)"""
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
            if page.formenv and raw.FPDFAnnot_GetSubtype(annot) == raw.FPDF_ANNOT_WIDGET and not (values["T"] and values["V"]) and \
                    raw.FPDFAnnot_GetFormFieldType(page.formenv, annot) in (raw.FPDF_FORMFIELD_TEXTFIELD, raw.FPDF_FORMFIELD_COMBOBOX, raw.FPDF_FORMFIELD_LISTBOX):
                # Several boxes can share one field, and then the name and value are on the parent.
                for key, read in (("T", raw.FPDFAnnot_GetFormFieldName), ("V", raw.FPDFAnnot_GetFormFieldValue)):
                    if not values[key]:
                        size = read(page.formenv, annot, None, 0)
                        buffer = ctypes.create_string_buffer(size)
                        read(page.formenv, annot, ctypes.cast(buffer, ctypes.POINTER(raw.FPDF_WCHAR)), size)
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
    """Form values and comments, which do not appear in the page text."""
    out = []
    for kind, v, at in _pdf_annotations(raw, page):
        if kind == raw.FPDF_ANNOT_WIDGET and v["V"]:
            out.append((f"{v['T']}: {v['V']}", at))
        elif kind not in (raw.FPDF_ANNOT_WIDGET, raw.FPDF_ANNOT_POPUP) and v["Contents"].strip():
            out.append((v["Contents"].replace("\r\n", "\n").replace("\r", "\n"), at))
    return out


def _garbled(text: str) -> bool:
    """Check for many private-use or replacement characters, which a PDF with bad font data produces."""
    letters = [c for c in text if not c.isspace()]
    bad = sum(c == "\ufffd" or "\ue000" <= c <= "\uf8ff" or c < " " for c in letters)
    return len(letters) >= 20 and bad / len(letters) > 0.1


# control characters that take up eight character slots
_HWP_WIDE = {1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23}


def _hwp(data: bytes) -> Document:
    olefile = _need("olefile", "HWP")
    if not olefile.isOleFile(io.BytesIO(data)):
        raise UnsupportedFile("This is not an HWP document. HWP 3.0 and older are not supported")
    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        if not ole.exists("FileHeader"):
            raise UnsupportedFile("This is not an HWP document")
        flags = struct.unpack_from("<I", ole.openstream("FileHeader").read(), 36)[0]
        if flags & 2:
            raise UnsupportedFile("Password-protected HWP files cannot be read")
        if flags & 4:
            raise UnsupportedFile("Distribution-locked HWP files are encrypted and cannot be read")
        sections = sorted((e for e in ole.listdir() if e[0] == "BodyText"), key=lambda e: int(re.sub(r"\D", "", e[1]) or 0))
        out, total = [], 0
        for entry in sections:
            raw = ole.openstream(entry).read()
            if flags & 1:
                d = zlib.decompressobj(-15)
                raw = d.decompress(raw, MAX_UNPACKED - total)
                if d.unconsumed_tail:
                    raise UnsupportedFile("The file is too large when unpacked")
            total += len(raw)
            out.append(_hwp_section(raw))
        pictures = [f"BinData/{e[1]}" for e in ole.listdir() if e[0] == "BinData" and len(e) > 1]
    return Document("\n".join(out), _picture_warning(pictures))


def _hwp_section(raw: bytes) -> str:
    """Read the records in order. Cells in the same table row are joined with tabs."""
    lines: list[str] = []
    row: int | None = None      # the table row being read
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
        if tag == 72 and len(body) >= 12:  # LIST_HEADER: for a table cell, the column and row numbers start at byte 8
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


# ── HTML and email ──────────────────────────────────────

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


# Headers people read. The rest is left out: routing, signatures and other notes between mail servers.
MAIL_HEADERS = ("From", "To", "Cc", "Bcc", "Reply-To", "Subject", "Date")
_MAIL_TYPES = {"text/html": ".html", "text/csv": ".csv", "application/json": ".json", "application/pdf": ".pdf", "message/rfc822": ".eml",
               "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
               "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx"}


class MailPart(NamedTuple):
    """One part of an email: a body, an attachment or a picture."""
    part: Message
    name: str                    # file name, empty for a body
    kind: str                    # extension that says how to read it, empty if it cannot be read
    data: "bytes | Message"
    text: str
    warnings: list[str]
    copy: bool = False           # an HTML version that says the same as the plain text


# Email programs often name an older code page than the one they use.
_CHARSETS = {"euc-kr": "cp949", "ks_c_5601-1987": "cp949", "ksc5601": "cp949", "gb2312": "gb18030", "gbk": "gb18030", "shift_jis": "cp932", "iso-8859-1": "cp1252"}
_ENCODED_WORD = re.compile(r"=\?([^?\s*]+)(?:\*[^?\s]*)?\?([bBqQ])\?([^?\r\n]*)\?=")


def _mail_decode(data: bytes, charset: str | None) -> str:
    """Always gives text. Text that is skipped here would stay unseen in a masked copy."""
    charset = (charset or "us-ascii").lower()
    try:
        text = decode(data) if charset in ("us-ascii", "ascii") else data.decode(_CHARSETS.get(charset, charset), "replace")
    except (LookupError, ValueError):
        text = data.decode("utf-8", "replace")
    return text.replace("\0", "")


def _word_bytes(text: str, kind: str) -> bytes:
    raw = text.encode("ascii", "ignore")
    if kind in "qQ":
        return a2b_qp(raw, header=True)
    raw = re.sub(rb"[^A-Za-z0-9+/]", b"", raw)
    return b64decode(raw[:len(raw) - (len(raw) % 4 == 1)] + b"==")


def _mail_text(raw: str) -> str:
    """A header value as people see it. Damaged addresses are kept, since they can still hold a name."""
    if any("\udc80" <= c <= "\udcff" for c in raw):
        raw = _mail_decode(raw.encode("utf-8", "surrogateescape"), None)
    raw = re.sub(r"(?<=\?=)\s+(?==\?)", "", raw)
    words: list[tuple[str, bytes]] = []
    out, pos = [], 0

    def flush() -> None:
        # One letter can be split over two words, so put the bytes of neighbours together first.
        out.extend(_mail_decode(data, charset) for charset, data in words)
        words.clear()

    for m in _ENCODED_WORD.finditer(raw):
        if m.start() > pos:
            flush()
            out.append(raw[pos:m.start()])
        data, charset = _word_bytes(m[3], m[2]), m[1].lower()
        if words and words[-1][0] == charset:
            words[-1] = charset, words[-1][1] + data
        else:
            words.append((charset, data))
        pos = m.end()
    flush()
    return re.sub(r"\s*[\r\n]\s*", " ", "".join(out) + raw[pos:]).strip()


def mail_headers(message: Message) -> list[tuple[str, str]]:
    out = []
    for title in MAIL_HEADERS:
        for k, v in message.raw_items():
            if k.lower() == title.lower() and (value := _mail_text(str(v))):
                if title not in ("Subject", "Date"):
                    value = re.sub(r'"([^",;:<>@()\\]*)"', r"\1", value)  # quotes that are not needed
                out.append((title, value))
    return out


def _mail_part(part: Message, depth: int) -> MailPart:
    name, declared = _mail_text(part.get_filename() or ""), part.get_content_type()
    data = part.get_payload(decode=True)
    if declared.startswith("message/") and isinstance(part.get_payload(), list):
        inner = part.get_payload()
        # A delivery report is a list of headers.
        data = inner[0] if declared == "message/rfc822" and inner else "\n\n".join("\n".join(f"{k}: {_mail_text(str(v))}" for k, v in m.raw_items()) for m in inner).encode()
    elif data is None:
        data = str(part.get_payload()).encode("utf-8", "surrogateescape")
    elif not name and part.get_content_maintype() == "text":
        data = _mail_decode(data, part.get_content_charset()).encode()
    kind = Path(name).suffix.lower()
    if not kind or kind not in SUPPORTED:
        kind = _MAIL_TYPES.get(declared, ".txt" if declared.startswith(("text/", "message/")) else "")
    if isinstance(data, Message):
        kind = ".eml"
    why = ""
    try:
        if kind == ".eml":
            if depth < 3:
                data = message_from_bytes(data, policy=policy.default) if isinstance(data, bytes) else data
                return MailPart(part, name, kind, data, *_mail(data, depth + 1))
        elif kind:
            kind = _sniff(data, kind)
            return MailPart(part, name, kind, data, *read_bytes(data, kind))
    except UnsupportedFile as e:
        why = f" ({e})"
    return MailPart(part, name, "", data, "", [f"Could not read an attachment: {name or 'attachment'}{why}"])


def _says_more(html: str, plain: str) -> bool:
    """Does the HTML version hold something that the plain version leaves out?"""
    words = set(re.findall(r"\w+", html))
    missing = words - set(re.findall(r"\w+", plain))
    return len(missing) > len(words) / 10 or any(c.isdigit() for w in missing for c in w)


def mail_parts(message: Message, depth: int = 0) -> list[MailPart]:
    def walk(part: Message) -> list[MailPart]:
        inner = part.get_payload()
        if part.get_content_maintype() != "multipart" or not isinstance(inner, list) or not inner:
            return [_mail_part(part, depth)]
        found = [p for child in inner for p in walk(child)]
        if part.get_content_subtype() == "alternative":
            bodies = [p for p in found if not p.name and p.part.get_content_type() in ("text/plain", "text/html")]
            plain = next((p.text for p in bodies if p.part.get_content_type() == "text/plain"), None)
            if plain is not None:
                return [p._replace(copy=True) if p in bodies and p.part.get_content_type() == "text/html" and not _says_more(p.text, plain) else p for p in found]
        return found
    return walk(message)


def mail_pieces(headers: list[tuple[str, str]], parts: list[MailPart]) -> list[Piece]:
    out: list[Piece] = []
    for i, (title, value) in enumerate(headers):
        out += [(f"{title}: ", None), (value, ("header", i)), ("\n", None)]
    for i, p in enumerate(parts):
        if p.copy:
            continue
        if p.name:
            out += [("\n[", None), (p.name, ("name", i)), ("]", None)]
        if p.kind:
            out += [("\n", None), (p.text, ("text", i))]
        out.append(("\n", None))
    return out


def _mail(message: Message, depth: int = 0) -> Document:
    parts = mail_parts(message, depth)
    warnings = [f"{p.name}: {w}" if p.name and p.kind else w for p in parts for w in p.warnings if p.kind != ".txt" or p.name]
    if not depth and any(p.defects for p in message.walk()):
        warnings.append("This email is damaged, so some of it may not have been read")
    return Document(_text(mail_pieces(mail_headers(message), parts)), warnings)


def _eml(data: bytes) -> Document:
    return _mail(message_from_bytes(data, policy=policy.default))


_READERS = {**{s: _package(s) for s in PIECES}, ".hwp": _hwp, ".pdf": _pdf,
            ".html": _html, ".htm": _html, ".eml": _eml}
