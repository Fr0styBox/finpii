"""Save a masked copy of a file with its layout kept.

The worst outcome is a value that looks masked but is still in the file. So:
- Not only the visible text is changed, but also places that hold copies of it: links, tracked changes, document properties, pivot caches.
- The finished copy is read again. If a masked value is still there, nothing is saved and RedactionError is raised.
- PDF pages with something to mask become pictures. With only a box on top, the text underneath could still be copied.
"""
from __future__ import annotations

import ctypes
import io
import os
import posixpath
import re
import tempfile
import zipfile
from base64 import encodebytes
from bisect import bisect_right
from email import message_from_bytes, policy
from email.header import Header
from email.message import Message
from html import unescape as unescape_html
from itertools import islice
from math import ceil
from pathlib import Path
from typing import Callable, Iterable, NamedTuple
from urllib.parse import unquote
from xml.etree.ElementTree import Element
from xml.sax.saxutils import escape, unescape

from .common import IDENTITY
from .files import (CHAIN, MAIL_HEADERS, PIECES, TEXT_TYPES, MailPart, Package, Piece, UnsupportedFile, _PDF_LOCK, _column, _need, _pdf_annotations, _sniff, _tag, _text,
                    decode_as, html_pieces, literal, mail_headers, mail_parts, mail_pieces, pdf_text, pdf_warnings, plain_text, read_bytes, sheet_parts, start_forms)
from .tables import csv_rows
from .types import Entity, Result, Status

REDACTABLE = (TEXT_TYPES | {".html", ".htm", ".eml", ".pdf", *PIECES}) - {""}


class RedactionError(RuntimeError):
    """A masked value is still in the result, so nothing was saved."""


class Edit(NamedTuple):
    start: int
    end: int
    label: str


# Values confirmed as one of these types are masked wherever else they appear. Amounts and dates can mean something else, so they are left out.
_EVERYWHERE = IDENTITY - {"BIRTH_DATE"} | {"SECRET", "WALLET_SECRET", "EMPLOYEE_ID", "ADDRESS", "VEHICLE", "ACCESS_CODE", "BIOMETRIC"}
_WORD = re.compile(r"[0-9A-Za-z가-힣]")
_START = re.compile(r"(?<![0-9A-Za-z가-힣])[0-9A-Za-z가-힣]")


class _Job:
    """What has been learned while masking one file."""

    def __init__(self, scan: Callable[[str], Result], levels: Iterable[int], include_suspected: bool, dpi: int):
        self.scan, self.levels, self.include_suspected, self.dpi = scan, set(levels), include_suspected, dpi
        self.values: dict[str, str] = {}   # value to mask wherever it appears: label
        self.cells: dict[str, str] = {}    # full value of a masked cell: label (used to find copies in pivots and charts)
        self.warnings: list[str] = []
        self.hidden = 0
        self.around: tuple[str, list[Edit]] | None = None  # what an email says about one of its parts: (text of the part, edits)
        self._names: dict[str, str] = {}

    def picked(self, result: Result) -> list[Entity]:
        return [e for e in result.entities if e.level in self.levels and (self.include_suspected or e.status is Status.CONFIRMED)]

    def learn(self, entities: Iterable[Entity]) -> None:
        for e in entities:
            v = re.sub(r"^\W+", "", e.text.strip())
            korean_name = e.type == "PERSON" and "가" <= v[:1] <= "힣"
            if e.type in _EVERYWHERE and e.status is Status.CONFIRMED and len(v) >= (3 if korean_name else 6) and (e.type != "PERSON" or korean_name or " " in v):
                self.values.setdefault(v, e.label)

    def find(self, text: str) -> list[Edit]:
        """Where known values appear. Longer values first."""
        if not self.values or not text:
            return []
        sizes = sorted({len(v) for v in self.values}, reverse=True)
        out, end = [], 0
        for m in _START.finditer(text):
            i = m.start()
            if i < end:
                continue
            for n in sizes:
                v = text[i:i + n]
                if len(v) == n and v in self.values and not (_WORD.match(v[-1]) and re.match(r"\d" if v[-1].isdigit() else r"[A-Za-z]" if v[-1] < "가" else r"(?!)", text[i + n:i + n + 1])):
                    out.append(Edit(i, i + n, self.values[v]))
                    end = i + n
                    break
        return out

    def main(self, text: str) -> tuple[Result, list[Edit]]:
        result = self.scan(text)
        picked = self.picked(result)
        self.learn(picked)
        edits = self.merge([Edit(e.start, e.end, e.label) for e in picked], self.find(text))
        if self.around and self.around[0] == text:
            edits, self.around = self.merge(edits, self.around[1]), None
        return result, edits

    def side(self, text: str, confirmed_only: bool = False) -> list[Edit]:
        """Text outside the main body."""
        picked = [e for e in self.picked(self.scan(text)) if not confirmed_only or e.status is Status.CONFIRMED] if len(text.strip()) > 1 else []
        self.learn(picked)
        return self.merge([Edit(e.start, e.end, e.label) for e in picked], self.find(text))

    @staticmethod
    def merge(first: list[Edit], second: list[Edit]) -> list[Edit]:
        out = sorted(first)
        starts = [e.start for e in out]
        extra = []
        for e in second:
            i = bisect_right(starts, e.end - 1)
            # Overlaps are masked already, so add only the pieces that are left.
            pos = e.start
            for k in out[max(0, i - 8):i]:
                if k.end <= pos:
                    continue
                if k.start > pos:
                    extra.append(Edit(pos, k.start, e.label))
                pos = max(pos, k.end)
            if pos < e.end:
                extra.append(Edit(pos, e.end, e.label))
        return sorted(out + extra)

    def name(self, value: str, label: str) -> str:
        """A word for places that cannot hold brackets and must be unique, such as sheet names and formulas."""
        if value not in self._names:
            bare = re.sub(r"\W", "", label)[:20] or "x"
            n = sum(re.fullmatch(re.escape(bare) + r"\d*", x) is not None for x in self._names.values())
            self._names[value] = f"{bare}{n + 1 if n else ''}"
        return self._names[value]


def _apply(text: str, edits: list[Edit], label: Callable[[Edit], str] = lambda e: f"[{e.label}]") -> str:
    out, pos = [], 0
    for e in edits:
        out += [text[pos:e.start], label(e)]
        pos = e.end
    return "".join(out) + text[pos:]


class _Change(NamedTuple):
    at: tuple
    old: str
    new: str


def _changes(pieces: list[Piece], edits: list[Edit], label: Callable[[Edit, tuple], str]) -> list[_Change]:
    """Turn edits given as text offsets into new text for each slot in the file. If a value spans slots, the label goes into the first."""
    out, k, pos, placed = [], 0, 0, -1
    for s, at in pieces:
        end = pos + len(s)
        while k < len(edits) and edits[k].end <= pos:
            k += 1
        if at is not None and k < len(edits) and edits[k].start < end:
            new, last, j = [], pos, k
            while j < len(edits) and edits[j].start < end:
                e = edits[j]
                new.append(s[max(last - pos, 0):max(e.start - pos, 0)])
                if placed < j:
                    new.append(label(e, at))
                    placed = j
                last = e.end
                j += 1
            new.append(s[max(last - pos, 0):])
            out.append(_Change(at, s, "".join(new)))
        pos = end
    return out


def _squeeze(s: str) -> str:
    return re.sub(r"\s", "", s)


# ── Text, JSON, HTML ────────────────────────────────────

def _encode(job: _Job, text: str, encoding: str) -> bytes:
    try:
        return text.encode(encoding)
    except UnicodeEncodeError:
        job.warnings.append(f"The labels cannot be written in {encoding}, so the file was saved as UTF-8")
        return text.encode("utf-8")


def _redact_text(job: _Job, data: bytes, suffix: str) -> tuple[Result, bytes]:
    raw, encoding = decode_as(data)
    text = plain_text(raw, suffix)
    result, edits = job.main(text)
    if suffix in (".json", ".jsonl"):
        return result, _encode(job, _json(text, edits), encoding)
    if suffix in (".csv", ".tsv"):
        cells = _by_cell(text, edits, suffix)
        text = _apply(text, cells)
        if cells != sorted(edits):
            # A value that ran into the next cells can have hidden another one there, so look once more.
            text = _apply(text, _by_cell(text, job.side(text), suffix))
        return result, _encode(job, text, encoding)
    return result, _encode(job, _apply(text, edits), encoding)


_PLACE_TITLE = re.compile(r"address|street|city|town|state|zip|post|county|country|province|district|region|suite|apt|unit|주소|우편|시도|구군", re.I)


def _by_cell(text: str, edits: list[Edit], suffix: str) -> list[Edit]:
    """Keep the separators of a CSV file, so that no row loses a column."""
    first = text.lstrip().split("\n", 1)[0]
    sep = "\t" if suffix == ".tsv" else max(",;\t|", key=first.count)
    out, k, titles = [], 0, None
    edits = sorted(edits)
    for row in csv_rows(text, re.escape(sep) if sep == "|" else sep):
        titles = titles or [text[a:b] for a, b in row]
        while k < len(edits) and edits[k].start <= row[-1][1]:
            e = edits[k]
            k += 1
            if e.end > row[-1][1] + 1:  # the value goes on in the next record
                edits.insert(k, Edit(row[-1][1] + 1, e.end, e.label))
            inside = [(i, max(a, e.start), min(b, e.end)) for i, (a, b) in enumerate(row) if a < e.end and e.start < b]
            for n, (i, a, b) in enumerate(inside):
                # The first cell holds the value. A later one counts only if it can be a part of it: the rest of an address, a name or a number.
                title = titles[i] if i < len(titles) else ""
                a += len(text[a:b]) - len(text[a:b].lstrip())
                if a < b and (n == 0 or re.search(r"\d", text[a:b]) or len(row) != len(titles) or titles == [text[x:y] for x, y in row] or _PLACE_TITLE.search(title)):
                    out.append(Edit(*(_whole_quote(text, row[i], x) for x in (a, b)), e.label))
    return out


def _whole_quote(text: str, cell: tuple[int, int], i: int) -> int:
    """A quote inside a quoted cell is written as "", so do not stop between the two."""
    start = cell[0]
    if text[start - 1:start] != '"' or not start < i < cell[1] or text[i] != '"':
        return i
    before = text[start:i]
    return i + (len(before) - len(before.rstrip('"'))) % 2


def _json(text: str, edits: list[Edit]) -> str:
    """Inside quotes only the value changes; an unquoted number becomes a string as a whole, so the JSON stays valid."""
    strings = [m.span() for m in re.finditer(r'"(?:[^"\\]|\\.)*"', text)]
    starts = [a for a, _ in strings]
    out: list[tuple[int, int, str]] = []
    for e in edits:
        i = bisect_right(starts, e.start) - 1
        placed = False
        pos = e.start
        while pos < e.end:
            i = bisect_right(starts, pos) - 1
            if i >= 0 and pos < strings[i][1]:
                a, b = max(pos, strings[i][0] + 1), min(e.end, strings[i][1] - 1)
                if a < b:
                    out.append((a, b, "" if placed else f"[{e.label}]"))
                    placed = True
                pos = strings[i][1]
                continue
            stop = min(e.end, starts[i + 1] if i + 1 < len(starts) else len(text))
            for m in re.finditer(r"-?\d[\d.eE+-]*", text[pos:stop]):
                a, b = pos + m.start(), pos + m.end()
                while a > 0 and text[a - 1] in "0123456789.eE+-":
                    a -= 1
                while b < len(text) and text[b] in "0123456789.eE+-":
                    b += 1
                if not out or out[-1][1] <= a:
                    out.append((a, b, f'"[{e.label}]"'))
                    placed = True
            pos = stop
    parts, pos = [], 0
    changed = sorted(out)
    for a, b, new in changed:
        if a < pos:
            continue
        # Do not cut an escape such as \\n in half.
        while a > pos and _half_escape(text, a):
            a += 1
        while _half_escape(text, b):
            b += 1
        parts += [text[pos:a], new]
        pos = b
    done = "".join(parts) + text[pos:]
    return _unique_keys(text, done) if changed else done


def _half_escape(text: str, i: int) -> bool:
    """Is position i inside an escape such as \\n or \\u0022?"""
    for k in range(i - 1, max(i - 6, -1), -1):
        if text[k] == "\\":
            n = k
            while n > 0 and text[n - 1] == "\\":
                n -= 1
            if (k - n) % 2 == 0:  # this one starts an escape
                return i - k < (6 if text[k + 1:k + 2] == "u" else 2)
            return False
    return False


_KEY = re.compile(r'"((?:[^"\\]|\\.)*)"(?=\s*:)|"(?:[^"\\]|\\.)*"')


def _unique_keys(before: str, after: str) -> str:
    """Two masked keys must not become the same key, or a reader keeps only one of the values. The second gets a number."""
    old = [m[1] for m in _KEY.finditer(before) if m[1] is not None]
    new = [m for m in _KEY.finditer(after) if m[1] is not None]
    if len(old) != len(new):
        return after
    names: dict[str, str] = {}
    taken = {k for k, m in zip(old, new) if k == m[1]}
    out, pos = [], 0
    for key, m in zip(old, new):
        if key == m[1]:
            continue
        if key not in names:
            name, n = m[1], 1
            while name in taken:
                n += 1
                name = re.sub(r"\](?!.*\])", f" {n}]", m[1], count=1)
            taken.add(name)
            names[key] = name
        out += [after[pos:m.start(1)], names[key]]
        pos = m.end(1)
    return "".join(out) + after[pos:]


def _redact_html(job: _Job, data: bytes, suffix: str) -> tuple[Result, bytes]:
    source, encoding = decode_as(data)
    pieces = html_pieces(source)
    result, edits = job.main(_text(pieces))
    out, pos = [], 0
    for (a, b), _, new in sorted(_changes(pieces, edits, lambda e, at: f"[{e.label}]"), key=lambda c: c.at):
        inside = source.rfind("<", 0, a) > source.rfind(">", 0, a)  # the value of an input box
        quote = source[a] if source[a] in "\"'" and source[b - 1] == source[a] and b - a > 1 else '"' if inside else ""
        out += [source[pos:a], quote + escape(new, {'"': "&quot;", "'": "&#39;"} if quote else {}) + quote]
        pos = b
    source = "".join(out) + source[pos:]
    # places not shown on screen: link addresses, comments, scripts
    decoded, at = _decoded(source)
    hidden = job.side(source, confirmed_only=True)
    hidden = job.merge(hidden, [Edit(at[e.start], at[e.end], e.label) for e in job.side(decoded, confirmed_only=True)])
    whole: list[Edit] = []
    for e in hidden:
        if whole and whole[-1].end == e.start and whole[-1].label == e.label:
            whole[-1] = Edit(whole[-1].start, e.end, e.label)
        else:
            whole.append(e)
    job.hidden += len(whole)
    return result, _encode(job, _in_tags(source, whole), encoding)


_TAG = re.compile(r"""<[A-Za-z](?:[^<>"']|"[^"]*"|'[^']*')*>""")
_VALUE = re.compile(r"""=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'<>]+))""")


def _in_tags(source: str, edits: list[Edit]) -> str:
    """Apply edits without breaking the HTML: an edit never runs past the attribute, the part of a query or the text it starts in."""
    if not edits:
        return source
    values, tags = [], []  # (start, end, needs quotes)
    for t in _TAG.finditer(source):
        tags.append(t.span())
        for m in _VALUE.finditer(source, t.start(), t.end()):
            n = 1 if m[1] is not None else 2 if m[2] is not None else 3
            values.append((*m.span(n), n == 3))
    starts, tag_starts = [v[0] for v in values], [t[0] for t in tags]
    out, pos, close = [], 0, -1
    for e in edits:
        if e.start < pos:
            continue
        i = bisect_right(starts, e.start) - 1
        if 0 <= i and e.start < values[i][1]:
            a, b, bare = values[i]
            end = min(e.end, b)
            # In a link such as ?otp=123456&page=2, only up to the next part
            if m := re.search(r"&(?:amp;)?(?=[\w.-]{1,40}=)", source[e.start:end]):
                end = e.start + m.start()
            if close >= 0 and a >= close:
                out += [source[pos:close], '"']
                pos, close = close, -1
            if bare and close < 0:
                out += [source[pos:a], '"']
                pos, close = a, b
        else:
            j = bisect_right(tag_starts, e.start) - 1
            address = j >= 0 and e.start == tags[j][0] + 1 and "@" in source[e.start:e.end]  # '<a@example.com>' written without &lt;
            if j >= 0 and e.start < tags[j][1] and not address:
                continue  # between the attributes, so not a value
            # Outside tags, as in a script: up to the next tag or the end of the string.
            stop = None if address else re.search(r"""<(?=[/A-Za-z!])|"|'(?=\s?[;,)}\]])|-->""", source[e.start:e.end])
            end = e.start + stop.start() if stop else e.end
            if end == e.start:
                continue
            if close >= 0:
                out += [source[pos:close], '"']
                pos, close = close, -1
        out += [source[pos:e.start], f"[{e.label}]"]
        pos = max(end, e.start)
    if close >= 0:
        out += [source[pos:close], '"']
        pos = close
    return "".join(out) + source[pos:]


_ESCAPED = re.compile(r"(?:%[\da-fA-F]{2})+|&(?:#\d{1,7}|#[xX][\da-fA-F]{1,6}|[A-Za-z]{2,8});")


def _decoded(source: str) -> tuple[str, list[int]]:
    """Text with %40 and &#64; turned into characters, and where each character starts in the source."""
    out: list[str] = []
    at: list[int] = []
    pos = 0
    for m in _ESCAPED.finditer(source):
        out.append(source[pos:m.start()])
        at += range(pos, m.start())
        i, pos = m.start(), m.end()
        if m[0][0] == "&":
            new = unescape_html(m[0])
            out.append(new)
            at += [i] * len(new)
            continue
        try:
            new = bytes.fromhex(m[0].replace("%", "")).decode()
        except ValueError:
            new = m[0]
            at += range(i, pos)
        else:
            for c in new:
                at.append(i)
                i += 3 * len(c.encode())
        out.append(new)
    out.append(source[pos:])
    at += range(pos, len(source) + 1)
    return "".join(out), at


# ── Word, Excel, PowerPoint, HWPX ───────────────────────

_TOKEN = re.compile(r"""<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|</[^>]*>|<[^>"']*(?:(?:"[^"]*"|'[^']*')[^>"']*)*>""", re.S)
_ATTRIBUTE = re.compile(r"""([^\s=<>/"']+)\s*=\s*("[^"]*"|'[^']*')""")


def _plain(s: str) -> str:
    s = re.sub(r"&#(x[\da-fA-F]+|\d+);", lambda m: chr(int(m[1][1:], 16) if m[1][0] == "x" else int(m[1])), s)
    return unescape(s, {"&quot;": '"', "&apos;": "'"})


class _Part:
    """One XML part. Only the edits change; the rest stays byte for byte (Office cannot open the file if namespace prefixes change)."""

    def __init__(self, raw: bytes, root: Element):
        self.source, self.encoding = decode_as(raw)
        self.root = root
        self.texts: dict[tuple[int, str], str] = {}         # (element, text/tail): new text
        self.attributes: dict[int, dict[str, str | None]] = {}  # element: {attribute name: new value, or None to remove it}
        self.elements: dict[int, Callable[[str, dict[str, str]], str]] = {}  # element: (prefix, original attributes) -> XML to put in its place

    @property
    def changed(self) -> bool:
        return bool(self.texts or self.attributes or self.elements)

    def render(self) -> bytes:
        order = self.root.iter()
        out: list[str] = []
        stack: list[tuple[Element, bool]] = []
        slot: tuple[int, str] | None = None
        hidden, pos, written = 0, 0, set()

        def text(raw: str) -> None:
            if hidden or not raw:
                return
            if slot in self.texts:
                if slot not in written:
                    written.add(slot)
                    out.append(escape(self.texts[slot]))
            else:
                out.append(raw)

        for m in _TOKEN.finditer(self.source):
            text(self.source[pos:m.start()])
            pos, token = m.end(), m.group()
            if token.startswith("<![CDATA["):
                text(token)
            elif token.startswith("<?"):
                if not hidden:
                    out.append(token)
            elif token.startswith("<!--"):
                pass
            elif token.startswith("</"):
                element, replaced = stack.pop()
                if replaced:
                    hidden -= 1
                elif not hidden:
                    out.append(token)
                slot = (id(element), "tail")
            else:
                element = next(order)
                closed, swap = token.endswith("/>"), self.elements.get(id(element))
                if swap and not hidden:
                    name = re.match(r"<([^\s/>]+)", token)[1]
                    out.append(swap(name[:name.index(":") + 1] if ":" in name else "", dict((k, v[1:-1]) for k, v in _ATTRIBUTE.findall(token))))
                elif not hidden:
                    out.append(self._start(token, element))
                if closed:
                    slot = (id(element), "tail")
                else:
                    hidden += bool(swap)
                    stack.append((element, bool(swap)))
                    slot = (id(element), "text")
        text(self.source[pos:])
        if stack or next(order, None) is not None:
            raise UnsupportedFile("The XML inside the document could not be edited")
        return "".join(out).encode(self.encoding)

    def _start(self, token: str, element: Element) -> str:
        wanted = self.attributes.get(id(element))
        new = self.texts.get((id(element), "text"), "")
        space = new != new.strip() and _tag(element) == "t" and "xml:space" not in token
        if not wanted and not space:
            return token
        left = dict(wanted or {})

        def swap(m: re.Match) -> str:
            local = m[1].rsplit(":", 1)[-1]
            if local not in left or m[1].startswith("xmlns"):
                return m[0]
            value = left.pop(local)
            return "" if value is None else f'{m[1]}="{escape(value, {chr(34): "&quot;"})}"'

        token = _ATTRIBUTE.sub(swap, token)
        more = "".join(f' {k}="{escape(v, {chr(34): "&quot;"})}"' for k, v in left.items() if v is not None) + (' xml:space="preserve"' if space else "")
        return re.sub(r"\s*(/?>)$", lambda m: more + m[1], token)


# elements that the reader skips but that hold text written by people
_WRITTEN = {"t", "delText", "instrText", "delInstrText", "text", "oddHeader", "evenHeader", "firstHeader", "oddFooter", "evenFooter", "firstFooter",
            "stringParam", "lpwstr", "lpstr", "shapeComment", "script"}
_FORMULA = {"f", "definedName", "formula1", "formula2", "formula", "calculatedColumnFormula", "totalsRowFormula"}
_CLEAN = {
    "docProps/core.xml": b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"/>',
    "docProps/app.xml": b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"/>',
    "docProps/custom.xml": b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/custom-properties"/>',
    "Preview/PrvText.txt": b"",
}
_WHITE_PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c49444154789c63f8ffff3f0005fe02fe0def46b80000000049454e44ae426082")
_DROP = re.compile(r"docProps/thumbnail\.\w+|xl/calcChain\.xml|xl/pivotCache/pivotCacheRecords\d*\.xml|_xmlsignatures/.*|xl/printerSettings/.*")
_DATE = re.compile(r"\d{4}-\d\d-\d\dT")
_WRITER = "-"  # used instead of an author's name


def _range(formula: str) -> list[tuple[str, int, int, int, int]] | None:
    """[(sheet, first column, first row, last column, last row)] of a reference such as 'Data'!$B$2:$B$9. None for named ranges."""
    out = []
    for m in re.finditer(r"(?:'((?:[^']|'')+)'|([^\s'!,()]+))!\$?([A-Z]{1,3})\$?(\d+)(?::\$?([A-Z]{1,3})\$?(\d+))?", formula):
        c, r = _column(m[3]), int(m[4])
        sheet = m[1].replace("''", "'") if m[1] else m[2]
        out.append((sheet.casefold(), c, r, _column(m[5]) if m[5] else c, int(m[6]) if m[6] else r))
    return out or None


def _walk(cells: list[tuple[str, int, int, int, int]]) -> Iterable[tuple[str, int, int]]:
    return ((s, c, r) for s, c1, r1, c2, r2 in cells for r in range(r1, r2 + 1) for c in range(c1, c2 + 1))


def _level(box: list[int], i: int, k: int) -> list[tuple[int, int]]:
    """Cell number i of a label range with several levels, which can run down or across."""
    c1, r1, c2, r2 = box
    down, across = (c1 + k, r1 + i), (c1 + i, r1 + k)
    return [down] if r2 - r1 >= c2 - c1 else [across]


class _Office:
    def __init__(self, job: _Job, data: bytes, suffix: str):
        self.job, self.suffix = job, suffix
        self.k = Package(data)
        self.parts: dict[str, _Part] = {}
        self.files: dict[str, bytes] = dict(_CLEAN)      # files to replace as a whole
        self.used: set[tuple[int, str]] = set()          # slots already read as main text
        self.masked: dict[str, dict[tuple[int, int], str]] = {}         # sheet name: {(column, row): new text} of masked cells
        self.inner: dict[str, _Office] = {}              # workbooks inside the document, such as the one behind a chart
        self.safe: set[int] = set()                      # chart and pivot copies of cells that were not masked
        self._raw: dict[str, dict[tuple[int, int], str]] = {}

    def part(self, name: str) -> _Part:
        if name not in self.parts:
            root = self.k.xml(name)
            self.parts[name] = _Part(self.k.zip.read(name), root)
        return self.parts[name]

    def run(self) -> tuple[Result, bytes]:
        pieces = PIECES[self.suffix](self.k)
        text = _text(pieces)
        result, edits = self.job.main(text)
        # Also finds known values where text runs into what precedes it, as in text boxes.
        alone, pos = [], 0
        for s, at in pieces:
            if at:
                alone += [Edit(pos + e.start, pos + e.end, e.label) for e in self.job.find(s)]
            pos += len(s)
        edits = self.job.merge(edits, alone)
        if self.suffix == ".docx":
            edits = self.job.merge(edits, self._before_edits(pieces))
        headers = self._table_headers() if self.suffix in (".xlsx", ".xlsm") else {}
        plain = {id(e) for e in headers}

        def label(e: Edit, at: tuple) -> str:
            if at[2] == "sheet" or id(at[1]) in plain:
                value = text[e.start:e.end].strip()
                self.job.values.setdefault(value, e.label)  # change the same name in formulas and table definitions too
                return self.job.name(value, e.label)
            return f"[{e.label}]"

        changes = _changes(pieces, edits, label)
        sheets = {_plain(at[1].get("name", "")).casefold() for _, at in pieces if at and at[2] == "sheet"}
        for i, c in enumerate(changes):
            if c.at[2] == "sheet":  # Sheet names cannot be empty, repeated or longer than 31 characters
                new, n = c.new.strip()[:28] or self.job.name(c.old, "Sheet"), 1
                while new.casefold() in sheets:
                    n += 1
                    new = f"{c.new.strip()[:28]}{n}"
                sheets.add(new.casefold())
                changes[i] = c._replace(new=new)
        for c in changes:
            name, element, where = c.at
            if where == "sheet":
                self.part(name).attributes.setdefault(id(element), {})["name"] = c.new
            elif where != "cell":
                self.part(name).texts[id(element), where] = c.new
        self.used = {(id(at[1]), at[2]) for _, at in pieces if at and at[2] in ("text", "tail")}
        if self.suffix in (".xlsx", ".xlsm"):
            self._cells([c for c in changes if c.at[2] == "cell"], headers)
        if self.suffix == ".hwpx":
            self._layout(changes)
        self._embedded()
        self._rest()
        new = {(id(c.at[1]), c.at[2]): c.new for c in changes}
        expected = "".join(new.get((id(at[1]), at[2]), s) if at else s for s, at in pieces)
        out = self._save()
        self._verify(out, expected)
        return result, out

    # ── Excel ──
    def _table_headers(self) -> dict[Element, tuple[str, Element]]:
        """Header cells of an Excel table and the column names in its definition. If they differ, Excel reports a damaged file."""
        out: dict[Element, tuple[str, Element]] = {}
        for _, sheet in sheet_parts(self.k):
            tables = [t for t in self._targets(sheet) if re.search(r"tables/[^/]+\.xml$", t) and t in self.k.names]
            if not tables:
                continue
            cells = {c.get("r"): c for c in self.k.xml(sheet).iter() if _tag(c) == "c"}
            for t in tables:
                root = self.k.xml(t)
                m = re.match(r"([A-Z]+)(\d+)", root.get("ref", ""))
                if not m or root.get("headerRowCount") == "0":
                    continue
                columns = [e for e in root.iter() if _tag(e) == "tableColumn"]
                by_column = {_column(r): c for r, c in cells.items() if r and re.fullmatch(r"[A-Z]+" + m[2], r)}
                for i, e in enumerate(columns):
                    if (c := by_column.get(_column(m[1]) + i)) is not None:
                        out[c] = (t, e)
        return out

    def _cells(self, changes: list[_Change], headers: dict[Element, tuple[str, Element]]) -> None:
        def inline(new: str):
            def build(p: str, attributes: dict[str, str]) -> str:
                keep = "".join(f' {k}="{v}"' for k, v in attributes.items() if k in ("r", "s", "ph"))
                return f'<{p}c{keep} t="inlineStr"><{p}is><{p}t xml:space="preserve">{escape(new)}</{p}t></{p}is></{p}c>'
            return build

        masked: dict[int, _Change] = {}
        broken: set[tuple[str, str]] = set()  # shared formulas whose base cell was masked, so other cells can no longer refer to it
        for c in changes:
            name, cell, _ = c.at
            masked[id(cell)] = c
            self.part(name).elements[id(cell)] = inline(c.new)
            for v in (c.old, next((e.text or "" for e in cell if _tag(e) == "v"), "") if cell.get("t", "n") != "s" else ""):
                if v.strip():
                    self.job.cells[v.strip()] = c.new
            for f in cell:
                if _tag(f) == "f" and f.get("t") == "shared" and f.get("si"):
                    broken.add((name, f.get("si", "")))
            if cell in headers:
                table, column = headers[cell]
                self.part(table).attributes.setdefault(id(column), {})["name"] = c.new
        users: dict[int, list[bool]] = {}
        for sheet, name in sheet_parts(self.k):
            for cell in (e for e in self.k.xml(name).iter() if _tag(e) == "c"):
                if id(cell) in masked and (m := re.fullmatch(r"[A-Z]+(\d+)", cell.get("r", ""))):
                    self.masked.setdefault(sheet.get("name", "").casefold(), {})[_column(m[0]), int(m[1])] = masked[id(cell)].new
                if cell.get("t") == "s":
                    v = next((e.text or "" for e in cell if _tag(e) == "v"), "")
                    if v:
                        users.setdefault(int(v), []).append(id(cell) in masked)
                if id(cell) not in masked:
                    for f in cell:
                        if _tag(f) == "f" and (name, f.get("si")) in broken and f.get("t") == "shared":
                            self.part(name).elements[id(f)] = lambda p, a: ""
        if "xl/sharedStrings.xml" in self.k.names:
            strings = self.part("xl/sharedStrings.xml")
            for i, si in enumerate(strings.root):
                # strings whose cells were all masked, or left behind by deleted cells
                if all(users.get(i, ())):
                    strings.elements[id(si)] = lambda p, a: f"<{p}si><{p}t></{p}t></{p}si>"

    # ── HWPX ──
    def _layout(self, changes: list[_Change]) -> None:
        """Remove the line layout of paragraphs whose length changed. Hancom Office works it out again on opening."""
        for name in {c.at[0] for c in changes}:
            parents = {id(child): e for e in self.k.xml(name).iter() for child in e}
            for c in changes:
                e = c.at[1] if c.at[0] == name else None
                while e is not None:
                    if _tag(e) == "p":
                        for child in e:
                            if _tag(child) == "linesegarray":
                                self.part(name).elements[id(child)] = lambda p, a: ""
                    e = parents.get(id(e))

    # ── Outside the main text ──
    def _targets(self, name: str) -> list[str]:
        folder, base = posixpath.split(name)
        rels = f"{folder}/_rels/{base}.rels"
        if rels not in self.k.names:
            return []
        return [self._resolve(rels, e.get("Target", "")) for e in self.k.xml(rels) if e.get("TargetMode") != "External"]

    @staticmethod
    def _resolve(rels: str, target: str) -> str:
        folder = posixpath.dirname(posixpath.dirname(rels))
        return target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))

    def _embedded(self) -> None:
        """Documents inside the document, such as the workbook behind a chart"""
        for name in self.k.names:
            suffix = posixpath.splitext(name)[1].lower()
            if suffix in PIECES and name not in self.files:
                try:
                    inner = _Office(self.job, self.k.zip.read(name), suffix)
                    with inner.k.zip:
                        result, self.files[name] = inner.run()
                    self.inner[name] = inner
                    self.job.hidden += len(self.job.picked(result))
                except (UnsupportedFile, zipfile.BadZipFile):
                    self.job.warnings.append(f"Could not mask a file embedded in the document: {posixpath.basename(name)}")

    def _rest(self) -> None:
        kinds = set()
        for name in self.k.names:
            if name in self.files or _DROP.fullmatch(name) or name.endswith("/"):
                continue
            if re.search(r"\.(?:xml|rels|vml|hpf|rdf)$", name, re.I):
                self._hidden(name)
            elif re.search(r"\.(?:bin|ole)$", name, re.I) and "printerSettings" not in name:
                kinds.add("macros" if "vba" in name.lower() else "embedded objects")
            elif re.fullmatch(r"Preview/.*\.(?:png|jpe?g|gif|bmp)", name, re.I):
                self.files[name] = _WHITE_PNG
        if kinds:
            self.job.warnings.append(f"Text inside {' and '.join(sorted(kinds))} was neither checked nor masked")
        self._drop()

    def _hidden(self, name: str) -> None:
        if name == "xl/sharedStrings.xml":
            return  # already handled while reading the cells
        root = self.k.xml(name)
        sheet = name.startswith("xl/worksheets/")
        custom = name.startswith("customXml/")
        pieces: list[Piece] = []
        deleted = self._revisions(name, root) if name.startswith("word/") else set()
        plain: list[tuple[Element, str, str]] = []
        copies = self._copies(name, root)
        for e in root.iter():
            tag = _tag(e)
            if id(e) in copies:
                self.job.hidden += 1
                if tag == "v":
                    self.part(name).texts[id(e), "text"] = copies[id(e)] or ""
                else:
                    self.part(name).attributes.setdefault(id(e), {}).update({"v": copies[id(e)]} if tag in ("n", "s") else {"minValue": None, "maxValue": None})
                if tag != "sharedItems":
                    continue
            if e.text and e.text.strip() and (id(e), "text") not in self.used and id(e) not in deleted:
                if custom or tag in _WRITTEN and not (sheet and tag == "t"):
                    pieces.append((e.text, (name, e, "text")))
                elif tag in _FORMULA or tag == "name" and "/charts/" in name:
                    plain.append((e, "text", e.text))
                elif tag == "author" or tag == "meta" and e.get("name") in ("creator", "lastsaveby") and name.endswith(".hpf"):
                    self.part(name).texts[id(e), "text"] = _WRITER
                elif name.endswith(".hpf") and (tag in ("title", "creator") or tag == "meta" and e.get("name") in ("subject", "description", "keyword")):
                    self.part(name).texts[id(e), "text"] = ""
                elif tag == "v" and not sheet:
                    self._copied(name, e, "text", e.text, pieces)
                elif not (sheet and tag in ("t", "v")):
                    plain.append((e, "text", e.text))
            if e.tail and e.tail.strip() and (id(e), "tail") not in self.used:
                plain.append((e, "tail", e.tail))
            if tag in ("p", "pt", "comment", "text", "si", "fldChar", "stringParam") or custom:
                pieces.append(("\n", None))
            if e.attrib and tag not in ("c", "row"):
                self._attributes(name, e, tag, pieces)
        text = _text(pieces)
        changes = _changes(pieces, self.job.side(text), lambda e, at: f"[{e.label}]")
        for c in changes:
            _, e, where = c.at
            if where == "text":
                self.part(name).texts[id(e), "text"] = c.new
            else:
                self.part(name).attributes.setdefault(id(e), {})[where] = c.new
        self.job.hidden += len(changes)
        for e, where, old in plain:
            new = self._bare(old)
            if _tag(e) in _FORMULA:
                new = self._constants(new)
            if new != old:
                self.part(name).texts[id(e), where] = new
                self.job.hidden += 1
        if name.endswith(".rels"):
            self._links(name, root)

    def _bare(self, text: str) -> str:
        """Formulas and defined names: unquoted numbers become 0, the rest a word without symbols."""
        def label(e: Edit) -> str:
            value = text[e.start:e.end]
            quoted = text.count('"', 0, e.start) % 2 or text.count("'", 0, e.start) % 2
            return "0" if value.isdigit() and not quoted else self.job.name(value, e.label)
        return _apply(text, self.job.find(text), label)

    def _constants(self, formula: str) -> str:
        """Fixed text written inside a formula, also when it is split as in "218-57-"&"4812"."""
        def swap(m: re.Match) -> str:
            first, last, chain = "", "", m[0]
            # In A2+2&" items" the 2 belongs to the sum, not to the text.
            if chain[0] != '"' and formula[:m.start()].rstrip()[-1:] in tuple("+-*/^%:"):
                n = chain.find("&") + 1
                first, chain = chain[:n], chain[n:]
            if chain[-1:] != '"' and formula[m.end():].lstrip()[:1] in tuple("+-*/^%:"):
                n = chain.rfind("&")
                chain, last = chain[:max(n, 0)], chain[max(n, 0):]
            value = literal(chain) or ""
            # "000-000-0000" is a number format, not a number.
            edits = self.job.side(value) if '"' in chain and len(value) > 3 and re.search(r"[1-9]|[^\W\d]", value) else []
            return first + '"' + _apply(value, edits).replace('"', '""') + '"' + last if edits else m[0]
        return CHAIN.sub(swap, formula)

    @staticmethod
    def _original(name: str, root: Element) -> list[Piece]:
        """Paragraphs with tracked changes, as they were before the changes. Slots are kept for all text."""
        out: list[Piece] = []

        def walk(e: Element, inserted: bool) -> bool:
            found = False
            for child in e:
                tag = _tag(child)
                if tag == "p":
                    paragraph(child)
                elif tag == "delText" or tag == "t" and not inserted:
                    out.append((child.text or "", (name, child, "text")))
                    found |= tag == "delText"
                elif tag == "t":
                    found = True
                elif tag in ("tab", "br", "cr"):
                    out.append(("\t" if tag == "tab" else "\n", None))
                else:
                    found |= walk(child, inserted or tag in ("ins", "moveTo"))
            return found

        def paragraph(e: Element) -> None:
            mark = len(out)
            if walk(e, False):
                out.append(("\n", None))
            else:
                del out[mark:]

        walk(root, False)
        return out

    def _before_edits(self, pieces: list[Piece]) -> list[Edit]:
        """Values that can be read in the text before the tracked changes, at their place in the current text."""
        where, pos = {}, 0
        for s, at in pieces:
            if at:
                where[id(at[1]), at[2]] = pos
            pos += len(s)
        out: list[Edit] = []
        for name in dict.fromkeys(at[0] for _, at in pieces if at):
            before = self._original(name, self.k.xml(name))
            if not before:
                continue
            spans, pos = [], 0
            for s, at in before:
                if at and s:
                    spans.append((pos, pos + len(s), where.get((id(at[1]), at[2]))))
                pos += len(s)
            ends = [b for _, b, _ in spans]
            for e in self.job.side(_text(before)):
                here: list[Edit] = []
                for a, b, main in spans[bisect_right(ends, e.start):]:
                    if a >= e.end:
                        break
                    if main is None:
                        continue
                    new = Edit(main + max(e.start, a) - a, main + min(e.end, b) - a, e.label)
                    if here and 0 <= new.start - here[-1].end <= 3:
                        here[-1] = Edit(here[-1].start, new.end, e.label)
                    else:
                        here.append(new)
                out += here
        return self.job.merge([], sorted(out))

    def _revisions(self, name: str, root: Element) -> set[int]:
        """Mask deleted text, read once in its paragraph and once alone. Returns the elements it has dealt with."""
        before = self._original(name, root)
        done = {id(at[1]) for _, at in before if at and _tag(at[1]) == "delText"}
        if not done:
            return done
        texts: dict[int, str] = {}
        for alone in (False, True):
            pieces: list[Piece] = []
            for s, at in before:
                if at and id(at[1]) in done:
                    pieces.append((texts.get(id(at[1]), s), at))
                elif not alone:
                    pieces.append((s, None))
                elif s and pieces and pieces[-1][1]:
                    pieces.append(("\n", None))
            for c in _changes(pieces, self.job.side(_text(pieces)), lambda e, at: f"[{e.label}]"):
                texts[id(c.at[1])] = c.new
                self.part(name).texts[id(c.at[1]), "text"] = c.new
        self.job.hidden += len(texts)
        return done

    def _value(self, sheet: str, at: tuple[int, int]) -> str:
        """What a cell of this workbook holds, as written in the file"""
        if sheet not in self._raw:
            self._raw[sheet] = {}
            for e, name in sheet_parts(self.k):
                if e.get("name", "").casefold() == sheet:
                    for c in (c for c in self.k.xml(name).iter() if _tag(c) == "c"):
                        if (m := re.fullmatch(r"[A-Z]+(\d+)", c.get("r", ""))) and c.get("t", "n") == "n":
                            self._raw[sheet][_column(m[0]), int(m[1])] = next((v.text or "" for v in c if _tag(v) == "v"), "")
        return self._raw[sheet].get(at, "")

    def _cells_of(self, formula: str) -> list[tuple[str, int, int, int, int]] | None:
        """The cells a chart formula points to. Follows a named range such as Data!Scores."""
        if cells := _range(formula):
            return cells
        m = re.fullmatch(r"(?:(?:'((?:[^']|'')+)'|([^\s'!]+))!)?([^\W\d][\w.]*)", formula.strip())
        if not m or "xl/workbook.xml" not in self.k.names:
            return None
        sheet = (m[1] or m[2] or "").replace("''", "'").casefold()
        book = self.k.xml("xl/workbook.xml")
        sheets = [e.get("name", "").casefold() for e in book.iter() if _tag(e) == "sheet"]
        found = [(e.get("localSheetId"), e.text or "") for e in book.iter() if _tag(e) == "definedName" and e.get("name", "").casefold() == m[3].casefold()]
        own = [t for i, t in found if i is not None and i.isdigit() and int(i) < len(sheets) and sheets[int(i)] == sheet]
        return _range(next(iter(own or [t for i, t in found if i is None]), ""))

    def _copies(self, name: str, root: Element) -> dict[int, str | None]:
        """Chart and pivot copies of masked cells, found by the cells they come from. Works for short numbers too, such as credit scores."""
        out: dict[int, str | None] = {}

        def same(a: str, b: str) -> bool:
            try:
                return float(a) == float(b)
            except ValueError:
                return False

        if "/charts/" in name:
            book = self if self.suffix in (".xlsx", ".xlsm") else next((self.inner[t] for t in self._targets(name) if t in self.inner), None)
            for ref in root.iter() if book else ():
                if _tag(ref) not in ("numRef", "strRef", "multiLvlStrRef"):
                    continue
                cells = book._cells_of(next((f.text or "" for f in ref if _tag(f) == "f"), ""))
                order = list(islice(_walk(cells or []), 100_000))
                levels = [e for e in ref.iter() if _tag(e) in ("lvl", "numCache", "strCache")]
                for depth, level in enumerate(levels):
                    points = [(int(pt.get("idx", 0)), v) for pt in level if _tag(pt) == "pt" for v in pt if _tag(v) == "v" and v.text]
                    if cells is None:  # the cells are unknown, so compare the values. A series counts only when all of it was masked.
                        found = [self.job.cells.get((v.text or "").strip()) for _, v in points]
                        out.update({id(v): "0" if _tag(level) == "numCache" else new for (_, v), new in zip(points, found) if new is not None and all(x is not None for x in found)})
                        continue
                    for i, v in points:
                        if len(levels) > 1:  # the innermost level is the last column (or row)
                            at = [(s, *p) for s, *box in cells for p in _level(box, i, len(levels) - 1 - depth)][0]
                        elif i < len(order):
                            at = order[i]
                        else:
                            continue
                        new = book.masked.get(at[0], {}).get(at[1:])
                        if new is not None:
                            out[id(v)] = "0" if _tag(level) == "numCache" else new
                        elif same(v.text or "", book._value(at[0], at[1:])):
                            self.safe.add(id(v))
        elif "pivotCacheDefinition" in name:
            source = next((e for e in root.iter() if _tag(e) == "worksheetSource"), None)
            cells = _range("'" + source.get("sheet", "").replace("'", "''") + "'!" + source.get("ref", "")) if source is not None and source.get("sheet") and source.get("ref") else None
            for i, field in enumerate(e for e in root.iter() if _tag(e) == "cacheField"):
                shared = next((e for e in field if _tag(e) == "sharedItems"), None)
                if shared is None:
                    continue
                items = [e for e in shared if _tag(e) in ("n", "s") and e.get("v")]
                known = [e for e in items if self.job.cells.get(e.get("v", "").strip())]
                if cells:
                    sheet, left, top, _, bottom = cells[0]
                    column = [(left + i, r) for r in range(top, min(bottom, top + 1_000_000) + 1)] if items or shared.get("minValue") else []
                    masked = self.masked.get(sheet, {})
                    if not any(at in masked for at in column):
                        now = {float(v) for at in column if (v := self._value(sheet, at))}
                        self.safe.update(id(e) for e in items if _tag(e) == "n" and float(e.get("v", "nan")) in now)
                        continue
                elif len(known) < len(items) or not known:
                    continue
                out.update({id(e): "0" if _tag(e) == "n" else self.job.cells[e.get("v", "").strip()] for e in known})
                if shared.get("minValue"):
                    out[id(shared)] = None
        return out

    def _copied(self, name: str, e: Element, where: str, value: str, pieces: list[Piece]) -> None:
        """Cell values copied into charts and pivots. A number cannot be replaced by text, so it becomes 0."""
        try:
            number = float(value)
        except ValueError:
            number = None
        key = value.strip()
        if id(e) in self.safe and not self.job.find(key):
            return
        if _tag(e) == "d":
            if key[:10] in self.job.cells:
                self.part(name).attributes.setdefault(id(e), {})[where] = "1900-01-01T00:00:00"
                self.job.hidden += 1
            return
        if number is not None and sum(c.isdigit() for c in key) < 4:
            return
        hit = self.job.cells.get(key) or (self.job.cells.get(str(int(number))) if number is not None and abs(number) < 1e17 and number.is_integer() else None)
        if hit or number is not None and self.job.find(key):
            text = _tag(e) == "s"
            new = "0" if number is not None and not text else hit or ""
            if where == "text":
                self.part(name).texts[id(e), "text"] = new
            else:
                self.part(name).attributes.setdefault(id(e), {})[where] = new
            self.job.hidden += 1
        elif number is None:
            pieces += [(value, (name, e, where)), ("\n", None)]

    def _attributes(self, name: str, e: Element, tag: str, pieces: list[Piece]) -> None:
        done = self.parts[name].attributes.get(id(e), {}) if name in self.parts else {}
        new: dict[str, str | None] = {}
        for key, value in e.attrib.items():
            local = key.rsplit("}", 1)[-1]
            if local in done or not value:
                continue
            if (local in ("author", "initials", "userId", "providerId") and tag not in ("userId",)
                    or tag in ("person", "cmAuthor", "trackChangeAuthor", "author") and local in ("displayName", "name")
                    or local == "userName" and tag in ("fileSharing", "header")):
                new[local] = _WRITER
            elif tag == "absPath" and local == "url":
                new[local] = ""
            elif tag == "pivotCacheDefinition" and local == "refreshedBy":
                new[local] = _WRITER
            elif "pivotCache" in name and local == "v":
                if tag not in ("s", "n", "d"):
                    continue
                self._copied(name, e, "v", value, pieces)
            elif local in ("descr", "title", "alt", "tooltip", "display"):
                pieces += [(value, (name, e, local)), ("\n", None)]
            elif len(value) >= 3 and not name.endswith((".rels", "[Content_Types].xml")) and self.job.values and not _DATE.match(value):
                bare = self._bare(value) if not value.isdigit() else value
                if bare != value:
                    new[local] = bare
        if tag == "pivotCacheDefinition":
            new.update({"id": None, "saveData": "0", "refreshOnLoad": "1"})  # drop the copy of the source data and have it rebuilt on opening
        if new:
            self.part(name).attributes.setdefault(id(e), {}).update(new)

    def _links(self, name: str, root: Element) -> None:
        for e in root:
            target = unquote(e.get("Target", ""))
            if target.startswith("#") and (new := self._bare(target)) != target:  # links to another sheet in the same document
                self.part(name).attributes.setdefault(id(e), {})["Target"] = new
            if e.get("TargetMode") != "External" or target.startswith("#"):
                continue
            if e.get("Type", "").endswith("/attachedTemplate"):
                new = "Normal.dotm"
            elif self.job.side(target.replace("mailto:", "").replace("tel:", "")) or re.match(r"file:|[A-Za-z]:\\|\\\\", target):
                new = "about:blank"
                self.job.hidden += 1
            else:
                continue
            self.part(name).attributes.setdefault(id(e), {})["Target"] = new

    def _drop(self) -> None:
        gone = {n for n in self.k.names if _DROP.fullmatch(n)}
        self.gone = gone
        if not gone:
            return
        nothing = lambda p, a: ""
        for name in self.k.names:
            if name.endswith(".rels") and name not in gone:
                for e in self.k.xml(name):
                    target = self._resolve(name, e.get("Target", ""))
                    if e.get("TargetMode") != "External" and (target in gone or target.startswith("_xmlsignatures/")):
                        self.part(name).elements[id(e)] = nothing
        if "[Content_Types].xml" in self.k.names:
            for e in self.k.xml("[Content_Types].xml"):
                if e.get("PartName", "").lstrip("/") in gone:
                    self.part("[Content_Types].xml").elements[id(e)] = nothing
        # Also remove relationships that point to printer settings.
        for name in self.k.names:
            if re.match(r"xl/(?:work|chart)sheets/[^/]+\.xml$", name) and any("printerSettings" in t for t in self._targets(name)):
                for e in self.k.xml(name).iter():
                    if _tag(e) == "pageSetup":
                        self.part(name).attributes.setdefault(id(e), {})["id"] = None

    def _save(self) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            seen = set()
            for info in self.k.zip.infolist():  # Keep the order and compression (hwpx needs mimetype first and uncompressed)
                name = info.filename
                if name in seen or name in self.gone:
                    continue
                seen.add(name)
                part = self.parts.get(name)
                body = self.files.get(name, part.render() if part and part.changed else None)
                fresh = zipfile.ZipInfo(name, info.date_time)
                fresh.compress_type, fresh.external_attr = info.compress_type, info.external_attr
                z.writestr(fresh, self.k.zip.read(info) if body is None else body)
        return out.getvalue()

    def _verify(self, data: bytes, expected: str) -> None:
        try:
            k = Package(data)
            with k.zip:
                if _squeeze(_text(PIECES[self.suffix](k))) != _squeeze(expected):
                    raise RedactionError("Nothing was saved: the masked copy did not read back as expected")
                for name in k.names:
                    if re.search(r"\.(?:xml|rels|vml|hpf|rdf)$", name, re.I):
                        # Numbers in attributes are left out: a coordinate or id can match by chance.
                        # Cells that use shared strings are all covered by the comparison above.
                        if name in ("[Content_Types].xml", "xl/sharedStrings.xml"):
                            continue
                        if name.startswith("word/") and self.job.find("".join(s for s, _ in self._original(name, k.xml(name)))):
                            raise RedactionError(f"Nothing was saved: a masked value is still in a tracked deletion ({name})")
                        strings = [s for e in k.xml(name).iter() if not name.endswith(".rels") or e.get("TargetMode") == "External" or e.get("Target", "").startswith("#")
                                   for s in (e.text, e.tail, *(v for v in e.attrib.values() if not v.isdigit() and not _DATE.match(v))) if s and len(s) > 1]
                        if self.job.find(unquote("\n".join(strings))):
                            raise RedactionError(f"Nothing was saved: a masked value is still in the file ({name})")
        except (UnsupportedFile, SyntaxError) as e:
            raise RedactionError(f"Nothing was saved: the masked copy is not valid ({e})") from e


def _redact_office(job: _Job, data: bytes, suffix: str) -> tuple[Result, bytes]:
    office = _Office(job, data, suffix)
    with office.k.zip:
        result, out = office.run()
        for name in office.k.names:
            if re.search(r"(?:media|BinData)/[^/]+\.(?:png|jpe?g|bmp|gif|tiff?|emf|wmf)$", name, re.I):
                job.warnings.append("Text inside pictures was not masked. Check the pictures yourself")
                break
    return result, out


# ── PDF ─────────────────────────────────────────────────

def _redact_pdf(job: _Job, data: bytes, suffix: str) -> tuple[Result, bytes]:
    pdfium = _need("pypdfium2", "PDF")
    raw = pdfium.raw
    with _PDF_LOCK:
        try:
            pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as e:
            raise UnsupportedFile("Could not read this PDF. It may be damaged or password-protected") from e
        new = pdfium.PdfDocument.new()
        try:
            if not start_forms(pdfium, pdf):
                job.warnings.append("This is an XFA form, and some of its content may not have been read. Check the result yourself")
            pages, places, links = pdf_text(pdfium, pdf)
        except BaseException:
            pdf.close()
            new.close()
            raise
    try:
        text = "\n\n".join(pages)
        result, edits = job.main(text)
        result.warnings += pdf_warnings(pages)
        boxes: dict[int, list] = {}
        starts, at = [], 0
        for p in pages:
            starts.append(at)
            at += len(p) + 2
        for e in edits:
            for i in range(e.start, e.end):
                n = bisect_right(starts, i) - 1
                j = i - starts[n]
                if j < len(places[n]) and places[n][j] is not None:
                    boxes.setdefault(n, []).append(places[n][j])
        for n, targets in enumerate(links):
            if any(job.side(unquote(u).replace("mailto:", "").replace("tel:", "")) for u in targets):
                boxes.setdefault(n, [])
                job.hidden += 1
        with _PDF_LOCK:
            layered, pictured = _has_layers(pdf), 0
            for n in range(len(pdf)):
                page = pdf[n]
                if n in boxes or any(k == raw.FPDF_ANNOT_WIDGET for k, _, _ in _pdf_annotations(raw, page)) or layered and _looks_different(pdfium, pdf, n):
                    _picture(pdfium, pdf, page, new, boxes.get(n, []), job.dpi)
                    pictured += 1
                else:
                    new.import_pages(pdf, [n])
                    _forget_writers(raw, new[len(new) - 1])
                page.close()
            out = io.BytesIO()
            new.save(out)
    finally:
        with _PDF_LOCK:
            new.close()
            pdf.close()
    check = read_bytes(out.getvalue(), ".pdf").text
    if job.find(check):
        raise RedactionError("Nothing was saved: a masked value is still in the PDF")
    if pictured:
        job.warnings.append(f"Pages turned into pictures: {pictured}. Their text can no longer be searched or copied")
    return result, out.getvalue()


def _has_layers(pdf) -> bool:
    """Does the document have layers that can be switched on and off? Saving it again unpacks the objects, so the name shows as plain text."""
    copy = io.BytesIO()
    pdf.save(copy)
    return b"/OCProperties" in copy.getbuffer().tobytes()


def _looks_different(pdfium, pdf, n: int) -> bool:
    """Moving a page drops the layer settings, which can reveal hidden content. Check that the moved page looks the same."""
    moved = pdfium.PdfDocument.new()
    try:
        moved.import_pages(pdf, [n])
        looks = []
        for page in (pdf[n], moved[0]):
            bitmap = page.render(scale=min(1.5, 2000 / max(*page.get_size(), 1)))
            looks.append(bytes(bitmap.buffer))
            bitmap.close()
            page.close()
        return looks[0] != looks[1]
    finally:
        moved.close()


def _forget_writers(raw, page) -> None:
    """Clear author names left in comments and highlights."""
    for i in range(raw.FPDFPage_GetAnnotCount(page)):
        annot = raw.FPDFPage_GetAnnot(page, i)
        if annot:
            if raw.FPDFAnnot_HasKey(annot, b"T"):
                empty = ctypes.create_string_buffer(b"\0\0")
                raw.FPDFAnnot_SetStringValue(annot, b"T", ctypes.cast(empty, ctypes.POINTER(raw.FPDF_WCHAR)))
            raw.FPDFPage_CloseAnnot(annot)
    page.close()


def _draw(pdfium, pdf, page, scale: float, band: int = 512):
    """Draw the page in horizontal strips. When a page with tens of thousands of lines is drawn large in one go, PDFium can silently drop some (pdf.js test file issue12295.pdf)."""
    raw = pdfium.raw
    w, h = (max(1, ceil(side * scale)) for side in page.get_size())
    bitmap = pdfium.PdfBitmap.new_native(w, h, raw.FPDFBitmap_BGR)
    bitmap.fill_rect((255, 255, 255, 255), 0, 0, w, h)
    start = ctypes.addressof(bitmap.buffer)
    for y in range(0, h, band):
        strip = raw.FPDFBitmap_CreateEx(w, min(band, h - y), raw.FPDFBitmap_BGR, start + y * bitmap.stride, bitmap.stride)
        try:
            raw.FPDF_RenderPageBitmap(strip, page, 0, -y, w, h, 0, raw.FPDF_ANNOT)
            if pdf.formenv:
                raw.FPDF_FFLDraw(pdf.formenv, strip, page, 0, -y, w, h, 0, raw.FPDF_ANNOT)
        finally:
            raw.FPDFBitmap_Destroy(strip)
    return bitmap


def _picture(pdfium, pdf, page, new, boxes: list, dpi: int) -> None:
    """Draw the page as a picture, black out the masked places and add it to the new document."""
    raw = pdfium.raw
    width, height = page.get_size()
    scale = min(dpi / 72, 8000 / max(width, height, 1))
    bitmap = _draw(pdfium, pdf, page, scale)
    w, h = bitmap.width, bitmap.height
    x, y = ctypes.c_int(), ctypes.c_int()
    runs: list[list[int]] = []
    for left, bottom, right, top in dict.fromkeys(boxes):
        corners = []
        for px, py in ((left, bottom), (left, top), (right, bottom), (right, top)):
            raw.FPDF_PageToDevice(page, 0, 0, w, h, 0, px, py, x, y)
            corners.append((x.value, y.value))
        a, b, c, d = min(p[0] for p in corners), min(p[1] for p in corners), max(p[0] for p in corners), max(p[1] for p in corners)
        last = runs[-1] if runs else None
        # Paint characters that follow each other on a line together with the gaps between them.
        small, tall = sorted((d - b, last[3] - last[1])) if last else (0, 0)
        if last and tall <= 1.6 * small and min(d, last[3]) - max(b, last[1]) > 0.7 * small and -small < a - last[2] < 1.5 * small:
            last[:] = [min(last[0], a), min(last[1], b), max(last[2], c), max(last[3], d)]
        else:
            runs.append([a, b, c, d])
    pad = max(1, round(scale * 0.7))
    for a, b, c, d in runs:
        raw.FPDFBitmap_FillRect(bitmap, a - pad, b - pad, c - a + 2 * pad, d - b + 2 * pad, 0xFF000000)
    image = pdfium.PdfImage.new(new)
    image.set_bitmap(bitmap)
    image.set_matrix(pdfium.PdfMatrix().scale(width, height))
    target = new.new_page(width, height)
    target.insert_obj(image)
    target.gen_content()
    target.close()
    bitmap.close()


# ── Email ───────────────────────────────────────────────

def _words(text: str) -> str:
    """Header text as ASCII."""
    return Header(text, "utf-8", maxlinelen=70).encode(linesep="\n") if text.strip() else text


def _header(title: str, value: str) -> str:
    if title in ("Subject", "Date"):
        value = value if value.isascii() and "=?" not in value else _words(value)
    else:  # Encode names only, so that addresses that stay still work.
        value = re.sub(r"(^|[,;:]\s*)([^<>,;:\"]*\[[^<>,;:\"]*?)(?=\s*<)", lambda m: f'{m[1]}"{m[2]}"' if m[2].isascii() else m[0], value)
        value = re.sub(r"""\"([^"]*[^\x00-\x7f][^"]*)\"|((?:(?![<>,;:\s])[\x00-\x7f])*[^\x00-\x7f](?:[^<>,;:]*[^<>,;:\s])?)""", lambda m: _words(m[1] or m[2]), value)
    # Lines may not be longer than 998 characters.
    line, out = f"{title}:", []
    for word in value.split():
        if len(line) + len(word) > 76 and line != f"{title}:":
            out.append(line)
            line = ""
        line += f" {word}"
    return "\n".join([*out, line])


def _file_name(key: str, name: str) -> str:
    if name.isascii() and len(name) < 60 and not re.search(r'[\x00-\x1f"\\]', name):
        return f';\n {key}="{name}"'
    # RFC 2231. Long names go over several lines.
    marks = ["%%%02X" % b if not chr(b).isalnum() or b > 127 else chr(b) for b in name.encode()]
    size = 18 if max(map(len, marks), default=0) > 1 else 50
    rows = [marks[i:i + size] for i in range(0, len(marks), size)] or [[]]
    start = "utf-8''"
    if len(rows) == 1:
        return f";\n {key}*=utf-8''{''.join(rows[0])}"
    return "".join(f";\n {key}*{i}*={'' if i else start}{''.join(row)}" for i, row in enumerate(rows))


def _redact_mail(job: _Job, data: "bytes | Message", suffix: str = ".eml", depth: int = 0) -> tuple[Result, bytes]:
    """Build the email again from what was read and masked. Anything that was not read, such as routing headers, stays behind."""
    message = message_from_bytes(data, policy=policy.default) if isinstance(data, bytes) else data
    headers, parts = mail_headers(message), mail_parts(message, depth)
    pieces = mail_pieces(headers, parts)
    text = _text(pieces)
    result, edits = job.main(text)
    edits = job.merge(edits, job.find(text))
    new = {c.at: c.new for c in _changes(pieces, edits, lambda e, at: f"[{e.label}]")}
    where, pos = {}, 0
    for s, at in pieces:
        if at:
            where[at] = pos
        pos += len(s)
    # Senders and recipients are often named again in the text, for example in a signature.
    people = sum(len(s) for s, at in pieces[:3 * len(headers)])
    for e in job.picked(result):
        if e.type == "PERSON" and e.end <= people and (" " in e.text and len(e.text) > 5 or "가" <= e.text[0] <= "힣" and len(e.text) > 2):
            job.values.setdefault(e.text, e.label)
    seen = _Job(job.scan, (), False, 0)
    seen.values = {" ".join(text[e.start:e.end].split()): e.label for e in edits if e.end - e.start > 2}
    top = "".join(f"{title}: {value}\n" for title, value in headers) + "\n"
    pictures = {p.part["Content-ID"].strip("<> \t\r\n"): f"picture{i}" for i, p in enumerate(parts)
                if p.part.get_content_maintype() == "image" and p.part["Content-ID"] and len(p.part["Content-ID"]) > 4}
    shown: set[str] = set()

    def html(raw: bytes) -> bytes:
        def swap(m: re.Match) -> str:
            shown.add(k := unquote(unescape_html(m[1])))
            return f"cid:{pictures[k]}" if k in pictures else "cid:"
        source, encoding = decode_as(raw)
        return re.sub(r"""cid:([^"'\s>)]+)""", swap, source, flags=re.I).encode(encoding)

    done: dict[int, tuple[str, str]] = {}
    names: list[str] = []
    for i, p in enumerate(parts):
        ending = posixpath.splitext(p.name)[1]
        name = new.get(("name", i), p.name)
        names.append(name if name.lower().endswith(ending.lower()) else name + ending)

    def body(i: int, p: MailPart) -> bytes | None:
        if p.kind not in REDACTABLE:
            return None
        if p.copy:
            here = [Edit(e.start - len(top), e.end - len(top), e.label) for e in job.picked(job.scan(top + p.text)) if e.start >= len(top)]
            job.around = p.text, job.merge(here, seen.find(p.text))
        else:
            a = where["text", i]
            job.around = p.text, [Edit(max(e.start - a, 0), min(e.end - a, len(p.text)), e.label) for e in edits if e.start < a + len(p.text) and e.end > a]
        cells, job.cells = job.cells, {}
        try:
            if p.kind == ".eml":
                return _redact_mail(job, p.data, depth=depth + 1)[1]
            return _WRITERS.get(p.kind, _redact_text)(job, html(p.data) if p.kind in (".html", ".htm") else p.data, p.kind)[1]
        except RedactionError:
            raise
        except _BROKEN:
            return None
        finally:
            job.around, job.cells = None, cells

    order = sorted(range(len(parts)), key=lambda i: parts[i].kind not in (".html", ".htm"))  # HTML first: it says which pictures are shown
    for i in order:
        p = parts[i]
        kind, extra = p.part.get_content_type(), ""
        identity = p.part["Content-ID"]
        picture = identity and pictures.get(identity.strip("<> \t\r\n"))
        out = body(i, p)
        if out is None and picture and identity.strip("<> \t\r\n") in shown:
            out = p.part.get_payload(decode=True)
            job.warnings.append("Text inside pictures was not masked. Check the pictures yourself")
        if out is None:
            job.warnings.append(f"Removed an attachment that cannot be masked: {p.name or kind}")
            kind, out, names[i] = "text/plain", f"[Attachment removed{': ' * bool(names[i])}{names[i]}]".encode(), ""
        elif p.kind:
            job.warnings += [f"{p.name}: {w}" if p.name else w for w in p.warnings if w.strip() and (p.name or p.kind == ".eml")]
        if not re.fullmatch(r"[\w.+-]+/[\w.+-]+", kind) or kind.startswith("message/") and p.kind != ".eml":
            kind = "text/plain"
        if not names[i] and kind.startswith("text/"):
            extra = "; charset=utf-8"
            for key, allowed in (("format", "flowed"), ("delsp", "yes"), ("method", "request|reply|cancel|publish")):
                if re.fullmatch(allowed, value := str(p.part.get_param(key, "")).lower()):
                    extra += f"; {key}={value}"
        lines = f"Content-Type: {kind}{extra}{_file_name('name', names[i]) if names[i] else ''}\n"
        if names[i]:
            lines += f"Content-Disposition: {'inline' if picture else 'attachment'}{_file_name('filename', names[i])}\n"
        if picture:
            lines += f"Content-ID: <{picture}>\n"
        if kind == "message/rfc822":
            done[id(p.part)] = lines + "Content-Transfer-Encoding: 7bit\n", out.decode("ascii").replace("\r\n", "\n")
        else:
            done[id(p.part)] = lines + "Content-Transfer-Encoding: base64\n", encodebytes(out).decode("ascii")

    count = 0

    def build(part: Message) -> tuple[str, str]:
        nonlocal count
        if id(part) in done:
            return done[id(part)]
        count += 1
        edge = f"=_finpii_{depth}_{count}"  # base64 never holds =_
        kind = part.get_content_subtype()
        inner = "".join(f"--{edge}\n{head}\n{content}\n" for head, content in map(build, part.get_payload()))
        return f'Content-Type: multipart/{kind if kind in ("alternative", "related") else "mixed"}; boundary="{edge}"\n', f"{inner}--{edge}--\n"

    head, content = build(message)
    masked = [(title, new.get(("header", i), value)) for i, (title, value) in enumerate(headers)]
    mail = "".join(_header(*h) + "\n" for h in masked) + "MIME-Version: 1.0\n" + head + "\n" + content
    if any(k.lower() not in {h.lower() for h in MAIL_HEADERS} and not k.lower().startswith(("content-", "mime-")) for k in message.keys()):
        note = "Technical email headers, such as Received, Message-ID and signatures, were removed"
        if note not in job.warnings:
            job.warnings.append(note)
    if not depth and any(p.defects for p in message.walk()):
        job.warnings.append("This email is damaged, so some of it may not have been read. Check the result yourself")
    if isinstance(data, bytes) and b"\r\n" in data[:2000]:
        mail = mail.replace("\n", "\r\n")
    saved = mail.encode("ascii")
    check = message_from_bytes(saved, policy=policy.default)
    again, back = mail_parts(check, depth), mail_headers(check)
    bare = lambda s: re.sub(r'[\s"]', "", s)
    if [(k, bare(v)) for k, v in back] != [(k, bare(v)) for k, v in masked] or [p.name for p in again] != names:
        raise RedactionError("Nothing was saved: the masked copy did not read back as expected")
    if job.find(_text(mail_pieces(back, again))) or any(job.find(p.text) for p in again):
        raise RedactionError("Nothing was saved: a masked value is still in the email")
    return result, saved


# ── Saving ──────────────────────────────────────────────

_BROKEN = (UnsupportedFile, zipfile.BadZipFile, SyntaxError, KeyError, IndexError, OSError, ValueError)
_WRITERS = {".pdf": _redact_pdf, ".html": _redact_html, ".htm": _redact_html, ".eml": _redact_mail, **{s: _redact_office for s in PIECES}}


def redact_bytes(scan: Callable[[str], Result], data: bytes, suffix: str, levels: Iterable[int] = (1, 2, 3), include_suspected: bool = True,
                 dpi: int = 200) -> tuple[Result, bytes]:
    suffix = _sniff(data, suffix.lower())
    if suffix not in REDACTABLE | {""}:
        hint = " Save it as hwpx in Hancom Office and try again." if suffix == ".hwp" else ""
        raise UnsupportedFile(f"Cannot save a masked copy of {suffix} files.{hint} (supported: {', '.join(sorted(REDACTABLE))})")
    read_bytes(data, suffix)  # gives a clear error here if the file cannot be read
    job = _Job(scan, levels, include_suspected, dpi)
    how = _WRITERS.get(suffix, _redact_text)
    for last in (False, False, True):
        known = len(job.values)
        try:
            result, out = how(job, data, suffix)
            break
        except RedactionError:
            # A value learned late from a link or comment may also be in the main text. Start over with everything known so far.
            if last or len(job.values) == known:
                raise
            job.warnings, job.hidden, job.cells = [], 0, {}
        except _BROKEN as e:
            if isinstance(e, UnsupportedFile):
                raise
            raise UnsupportedFile(f"Could not edit this {suffix} file. Part of it may be damaged ({type(e).__name__})") from e
    result.warnings += job.warnings
    if job.hidden:
        result.warnings.append(f"Also masked in places not shown on screen, such as links, tracked changes and chart data: {job.hidden}")
    return result, out


def redact_file(scan: Callable[[str], Result], source: str | Path, output: str | Path, levels: Iterable[int] = (1, 2, 3), include_suspected: bool = True,
                overwrite: bool = False, dpi: int = 200) -> Result:
    source, output = Path(source), Path(output)
    if output.exists() and (output.samefile(source) or not overwrite):
        raise FileExistsError(f"This file already exists: {output}" if not output.samefile(source) else "The original cannot be overwritten. Choose another name")
    data = source.read_bytes()
    kind = _sniff(data, source.suffix.lower())
    if kind != output.suffix.lower():
        raise ValueError(f"The output needs the same extension as the original: {kind or '(none)'}")
    result, out = redact_bytes(scan, data, source.suffix, levels, include_suspected, dpi)
    # Leaves no half-written file if this is interrupted.
    handle, temporary = tempfile.mkstemp(dir=output.parent, prefix=".finpii-")
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(out)
        os.replace(temporary, output)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return result
