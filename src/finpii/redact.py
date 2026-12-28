"""원본 파일의 서식을 살린 채 개인정보를 가려 새 파일로 저장한다.

가린 줄 알았는데 남아 있는 것이 가장 위험하다. 그래서
- 눈에 보이는 글자뿐 아니라 링크, 변경 기록, 문서 속성, 피벗 캐시처럼 같은 값이 복사되어 있는 곳도 고친다.
- 다 만든 뒤 다시 읽어, 가린 값이 남아 있으면 저장하지 않고 RedactionError를 낸다.
- PDF는 가릴 것이 있는 쪽을 그림으로 바꾼다. 글자 위에 상자만 덮으면 글자를 복사할 수 있기 때문이다.
"""
from __future__ import annotations

import ctypes
import io
import os
import posixpath
import re
import tempfile
import zipfile
from bisect import bisect_right
from math import ceil
from pathlib import Path
from typing import Callable, Iterable, NamedTuple
from urllib.parse import unquote
from xml.etree.ElementTree import Element
from xml.sax.saxutils import escape, unescape

from .common import IDENTITY
from .files import (PIECES, TEXT_TYPES, Package, Piece, UnsupportedFile, _PDF_LOCK, _column, _need, _pdf_annotations, _sniff, _tag, _text,
                    decode_as, html_pieces, pdf_text, pdf_warnings, plain_text, read_bytes, sheet_parts)
from .types import Entity, Result, Status

REDACTABLE = (TEXT_TYPES | {".html", ".htm", ".pdf", *PIECES}) - {""}


class RedactionError(RuntimeError):
    """가린 값이 결과 파일에 남아 있어 저장하지 않았다."""


class Edit(NamedTuple):
    start: int
    end: int
    label: str


# 이 유형으로 확정된 값은 문서의 어디에 또 나와도 가린다. 금액이나 날짜는 다른 뜻일 수 있어 뺀다.
_EVERYWHERE = IDENTITY - {"BIRTH_DATE"} | {"SECRET", "WALLET_SECRET", "EMPLOYEE_ID", "ADDRESS", "VEHICLE", "ACCESS_CODE", "BIOMETRIC"}
_WORD = re.compile(r"[0-9A-Za-z가-힣]")
_START = re.compile(r"(?<![0-9A-Za-z가-힣])[0-9A-Za-z가-힣]")


class _Job:
    """파일 하나를 가리는 동안 알게 된 값들."""

    def __init__(self, scan: Callable[[str], Result], levels: Iterable[int], include_suspected: bool, dpi: int):
        self.scan, self.levels, self.include_suspected, self.dpi = scan, set(levels), include_suspected, dpi
        self.values: dict[str, str] = {}   # 어디에 있든 가릴 값: 라벨
        self.cells: dict[str, str] = {}    # 가린 칸의 값 전체: 라벨 (피벗·차트에 복사된 값을 찾는다)
        self.warnings: list[str] = []
        self.hidden = 0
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
        """알고 있는 값이 나오는 곳. 긴 값을 먼저 본다."""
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
                if v in self.values and not (_WORD.match(v[-1]) and re.match(r"\d" if v[-1].isdigit() else r"[A-Za-z]" if v[-1] < "가" else r"(?!)", text[i + n:i + n + 1])):
                    out.append(Edit(i, i + n, self.values[v]))
                    end = i + n
                    break
        return out

    def main(self, text: str) -> tuple[Result, list[Edit]]:
        result = self.scan(text)
        picked = self.picked(result)
        self.learn(picked)
        return result, self.merge([Edit(e.start, e.end, e.label) for e in picked], self.find(text))

    def side(self, text: str, confirmed_only: bool = False) -> list[Edit]:
        """본문이 아닌 곳의 글자."""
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
            # 겹치는 부분은 이미 가리므로 남는 조각만 더한다.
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
        """시트 이름과 수식처럼 괄호를 쓸 수 없고 서로 달라야 하는 곳에 넣을 말."""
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
    """글자 위치로 적힌 고칠 곳을 파일 속 자리별 새 글자로 바꾼다. 값이 여러 자리에 걸치면 첫 자리에 라벨을 넣는다."""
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


# ── 텍스트, JSON, HTML ──────────────────────────────────

def _encode(job: _Job, text: str, encoding: str) -> bytes:
    try:
        return text.encode(encoding)
    except UnicodeEncodeError:
        job.warnings.append(f"{encoding}로는 라벨을 적을 수 없어 UTF-8로 저장했습니다")
        return text.encode("utf-8")


def _redact_text(job: _Job, data: bytes, suffix: str) -> tuple[Result, bytes]:
    raw, encoding = decode_as(data)
    text = plain_text(raw, suffix)
    result, edits = job.main(text)
    if suffix in (".json", ".jsonl"):
        return result, _encode(job, _json(text, edits), encoding)
    return result, _encode(job, _apply(text, edits), encoding)


def _json(text: str, edits: list[Edit]) -> str:
    """따옴표 안에서는 값만 바꾸고, 따옴표 없는 숫자는 통째로 문자열로 바꿔 올바른 JSON을 유지한다."""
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
    for a, b, new in sorted(out):
        if a >= pos:
            parts += [text[pos:a], new]
            pos = b
    return "".join(parts) + text[pos:]


def _redact_html(job: _Job, data: bytes, suffix: str) -> tuple[Result, bytes]:
    source, encoding = decode_as(data)
    pieces = html_pieces(source)
    result, edits = job.main(_text(pieces))
    out, pos = [], 0
    for (a, b), _, new in sorted(_changes(pieces, edits, lambda e, at: f"[{e.label}]"), key=lambda c: c.at):
        quote = source[a] if source[a] in "\"'" and source[b - 1] == source[a] and b - a > 1 else ""
        out += [source[pos:a], quote + escape(new, {'"': "&quot;", "'": "&#39;"} if quote else {}) + quote]
        pos = b
    source = "".join(out) + source[pos:]
    # 링크 주소, 주석, 스크립트처럼 화면에 보이지 않는 곳
    hidden = job.side(source, confirmed_only=True)
    job.hidden += len(hidden)
    return result, _encode(job, _apply(source, hidden), encoding)


# ── 워드, 엑셀, 파워포인트, 한글(hwpx) ──────────────────

_TOKEN = re.compile(r"""<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|</[^>]*>|<[^>"']*(?:(?:"[^"]*"|'[^']*')[^>"']*)*>""", re.S)
_ATTRIBUTE = re.compile(r"""([^\s=<>/"']+)\s*=\s*("[^"]*"|'[^']*')""")


def _plain(s: str) -> str:
    s = re.sub(r"&#(x[\da-fA-F]+|\d+);", lambda m: chr(int(m[1][1:], 16) if m[1][0] == "x" else int(m[1])), s)
    return unescape(s, {"&quot;": '"', "&apos;": "'"})


class _Part:
    """XML 파트 하나. 고친 곳만 바꾸고 나머지는 원문을 그대로 둔다 (이름공간 접두사가 바뀌면 오피스가 파일을 열지 못한다)."""

    def __init__(self, raw: bytes, root: Element):
        self.source, self.encoding = decode_as(raw)
        self.root = root
        self.texts: dict[tuple[int, str], str] = {}         # (요소, text/tail): 새 글자
        self.attributes: dict[int, dict[str, str | None]] = {}  # 요소: {속성 이름: 새 값. None이면 지운다}
        self.elements: dict[int, Callable[[str, dict[str, str]], str]] = {}  # 요소: (접두사, 원래 속성) -> 대신 넣을 XML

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
            raise UnsupportedFile("문서 안의 XML을 고칠 수 없습니다")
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


# 본문을 읽을 때는 보지 않지만 사람이 쓴 글자가 들어 있는 요소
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
_WRITER = "-"  # 작성자 이름 대신 넣는 말


class _Office:
    def __init__(self, job: _Job, data: bytes, suffix: str):
        self.job, self.suffix = job, suffix
        self.k = Package(data)
        self.parts: dict[str, _Part] = {}
        self.files: dict[str, bytes] = dict(_CLEAN)      # 내용을 통째로 바꿀 파일
        self.used: set[tuple[int, str]] = set()          # 본문으로 이미 읽은 자리

    def part(self, name: str) -> _Part:
        if name not in self.parts:
            root = self.k.xml(name)
            self.parts[name] = _Part(self.k.zip.read(name), root)
        return self.parts[name]

    def run(self) -> tuple[Result, bytes]:
        pieces = PIECES[self.suffix](self.k)
        text = _text(pieces)
        result, edits = self.job.main(text)
        # 글상자처럼 앞 글자와 붙어 읽히는 자리에서도 아는 값을 찾는다.
        alone, pos = [], 0
        for s, at in pieces:
            if at:
                alone += [Edit(pos + e.start, pos + e.end, e.label) for e in self.job.find(s)]
            pos += len(s)
        edits = self.job.merge(edits, alone)
        headers = self._table_headers() if self.suffix in (".xlsx", ".xlsm") else {}
        plain = {id(e) for e in headers}

        def label(e: Edit, at: tuple) -> str:
            if at[2] == "sheet" or id(at[1]) in plain:
                value = text[e.start:e.end].strip()
                self.job.values.setdefault(value, e.label)  # 수식과 표 정의에 있는 같은 이름도 함께 바꾼다
                return self.job.name(value, e.label)
            return f"[{e.label}]"

        changes = _changes(pieces, edits, label)
        sheets = {_plain(at[1].get("name", "")).casefold() for _, at in pieces if at and at[2] == "sheet"}
        for i, c in enumerate(changes):
            if c.at[2] == "sheet":  # 시트 이름은 비거나 겹치거나 31자를 넘을 수 없다
                new, n = c.new.strip()[:28] or self.job.name(c.old, "시트"), 1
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

    # ── 엑셀 ──
    def _table_headers(self) -> dict[Element, tuple[str, Element]]:
        """엑셀 '표'의 제목 칸과 표 정의 속 열 이름. 둘이 다르면 엑셀이 파일이 손상됐다고 본다."""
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
        broken: set[tuple[str, str]] = set()  # 기준 칸을 가려 다른 칸이 참조할 수 없게 된 공유 수식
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
        for _, name in sheet_parts(self.k):
            for cell in (e for e in self.k.xml(name).iter() if _tag(e) == "c"):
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
                # 쓰는 칸을 모두 가렸거나, 지운 칸이 남긴 글자
                if all(users.get(i, ())):
                    strings.elements[id(si)] = lambda p, a: f"<{p}si><{p}t></{p}t></{p}si>"

    # ── 한글 ──
    def _layout(self, changes: list[_Change]) -> None:
        """글자 수가 바뀐 문단의 줄 배치 기록을 지운다. 한글이 열 때 다시 계산한다."""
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

    # ── 본문이 아닌 곳 ──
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
        """차트 원본 엑셀처럼 문서 안에 든 문서"""
        for name in self.k.names:
            suffix = posixpath.splitext(name)[1].lower()
            if suffix in PIECES and name not in self.files:
                try:
                    inner = _Office(self.job, self.k.zip.read(name), suffix)
                    with inner.k.zip:
                        result, self.files[name] = inner.run()
                    self.job.hidden += len(self.job.picked(result))
                except (UnsupportedFile, zipfile.BadZipFile):
                    self.job.warnings.append(f"문서 안에 든 파일을 가리지 못했습니다: {posixpath.basename(name)}")

    def _rest(self) -> None:
        kinds = set()
        for name in self.k.names:
            if name in self.files or _DROP.fullmatch(name) or name.endswith("/"):
                continue
            if re.search(r"\.(?:xml|rels|vml|hpf|rdf)$", name, re.I):
                self._hidden(name)
            elif re.search(r"\.(?:bin|ole)$", name, re.I) and "printerSettings" not in name:
                kinds.add("매크로" if "vba" in name.lower() else "내장 개체")
            elif re.fullmatch(r"Preview/.*\.(?:png|jpe?g|gif|bmp)", name, re.I):
                self.files[name] = _WHITE_PNG
        if kinds:
            self.job.warnings.append(f"{', '.join(sorted(kinds))} 안의 글자는 확인하지도 가리지도 못했습니다")
        self._drop()

    def _hidden(self, name: str) -> None:
        if name == "xl/sharedStrings.xml":
            return  # 칸을 읽을 때 이미 처리했다
        root = self.k.xml(name)
        sheet = name.startswith("xl/worksheets/")
        custom = name.startswith("customXml/")
        pieces: list[Piece] = []
        plain: list[tuple[Element, str, str]] = []
        for e in root.iter():
            tag = _tag(e)
            if e.text and e.text.strip() and (id(e), "text") not in self.used:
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
            if tag in ("p", "pt", "comment", "text", "si", "instrText", "delText", "stringParam") or custom:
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
            if new != old:
                self.part(name).texts[id(e), where] = new
                self.job.hidden += 1
        if name.endswith(".rels"):
            self._links(name, root)

    def _bare(self, text: str) -> str:
        """수식과 이름 정의: 따옴표 없는 숫자는 0으로, 나머지는 기호 없는 말로 바꾼다."""
        def label(e: Edit) -> str:
            value = text[e.start:e.end]
            quoted = text.count('"', 0, e.start) % 2 or text.count("'", 0, e.start) % 2
            return "0" if value.isdigit() and not quoted else self.job.name(value, e.label)
        return _apply(text, self.job.find(text), label)

    def _copied(self, name: str, e: Element, where: str, value: str, pieces: list[Piece]) -> None:
        """차트나 피벗에 복사된 칸의 값. 숫자 자리에는 글자를 넣을 수 없어 0으로 바꾼다."""
        try:
            number = float(value)
        except ValueError:
            number = None
        key = value.strip()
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
            new.update({"id": None, "saveData": "0", "refreshOnLoad": "1"})  # 원본 데이터 사본을 버리고 열 때 다시 만들게 한다
        if new:
            self.part(name).attributes.setdefault(id(e), {}).update(new)

    def _links(self, name: str, root: Element) -> None:
        for e in root:
            target = unquote(e.get("Target", ""))
            if target.startswith("#") and (new := self._bare(target)) != target:  # 문서 안의 다른 시트로 가는 링크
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
        # 인쇄 설정을 가리키는 연결도 지운다.
        for name in self.k.names:
            if re.match(r"xl/(?:work|chart)sheets/[^/]+\.xml$", name) and any("printerSettings" in t for t in self._targets(name)):
                for e in self.k.xml(name).iter():
                    if _tag(e) == "pageSetup":
                        self.part(name).attributes.setdefault(id(e), {})["id"] = None

    def _save(self) -> bytes:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            seen = set()
            for info in self.k.zip.infolist():  # 순서와 압축 방식을 지킨다 (hwpx는 mimetype이 맨 앞에 압축 없이 있어야 한다)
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
                    raise RedactionError("저장한 파일을 다시 읽었더니 예상과 달라 저장하지 않았습니다")
                for name in k.names:
                    if re.search(r"\.(?:xml|rels|vml|hpf|rdf)$", name, re.I):
                        # 속성에 있는 숫자는 좌표나 번호가 우연히 같은 것일 수 있어 뺀다.
                        # 공유 문자열은 쓰는 칸이 모두 위의 비교에 들어 있다.
                        if name in ("[Content_Types].xml", "xl/sharedStrings.xml"):
                            continue
                        strings = [s for e in k.xml(name).iter() if not name.endswith(".rels") or e.get("TargetMode") == "External" or e.get("Target", "").startswith("#")
                                   for s in (e.text, e.tail, *(v for v in e.attrib.values() if not v.isdigit() and not _DATE.match(v))) if s and len(s) > 1]
                        if self.job.find(unquote("\n".join(strings))):
                            raise RedactionError(f"가린 값이 파일 안에 남아 있어 저장하지 않았습니다 ({name})")
        except (UnsupportedFile, SyntaxError) as e:
            raise RedactionError(f"가린 파일이 올바르지 않아 저장하지 않았습니다 ({e})") from e


def _redact_office(job: _Job, data: bytes, suffix: str) -> tuple[Result, bytes]:
    office = _Office(job, data, suffix)
    with office.k.zip:
        result, out = office.run()
        for name in office.k.names:
            if re.search(r"(?:media|BinData)/[^/]+\.(?:png|jpe?g|bmp|gif|tiff?|emf|wmf)$", name, re.I):
                job.warnings.append("그림 속의 글자는 가리지 못했습니다. 그림을 직접 확인하세요")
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
            raise UnsupportedFile("PDF를 읽지 못했습니다. 손상되었거나 암호가 걸려 있을 수 있습니다") from e
        new = pdfium.PdfDocument.new()
        try:
            if pdf.get_formtype() in (raw.FORMTYPE_XFA_FULL, raw.FORMTYPE_XFA_FOREGROUND):
                job.warnings.append("XFA 양식의 내용은 읽지 못했을 수 있습니다. 결과를 직접 확인하세요")
            else:
                pdf.init_forms()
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
        raise RedactionError("가린 값이 PDF에 남아 있어 저장하지 않았습니다")
    if pictured:
        job.warnings.append(f"{pictured}쪽을 그림으로 바꿨습니다. 그 쪽의 글자는 검색하거나 복사할 수 없습니다")
    return result, out.getvalue()


def _has_layers(pdf) -> bool:
    """켜고 끄는 레이어가 있는 문서인지 본다. 다시 저장하면 압축된 객체도 풀려서 이름이 그대로 보인다."""
    copy = io.BytesIO()
    pdf.save(copy)
    return b"/OCProperties" in copy.getbuffer().tobytes()


def _looks_different(pdfium, pdf, n: int) -> bool:
    """쪽을 옮기면 레이어 설정이 빠져, 숨겨 둔 내용이 드러날 수 있다. 옮긴 모습이 원본과 같은지 본다."""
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
    """메모와 형광펜에 남은 작성자 이름을 지운다."""
    for i in range(raw.FPDFPage_GetAnnotCount(page)):
        annot = raw.FPDFPage_GetAnnot(page, i)
        if annot:
            if raw.FPDFAnnot_HasKey(annot, b"T"):
                empty = ctypes.create_string_buffer(b"\0\0")
                raw.FPDFAnnot_SetStringValue(annot, b"T", ctypes.cast(empty, ctypes.POINTER(raw.FPDF_WCHAR)))
            raw.FPDFPage_CloseAnnot(annot)
    page.close()


def _draw(pdfium, pdf, page, scale: float, band: int = 512):
    """쪽을 가로 띠로 나눠 그린다. 선이 수만 개인 쪽을 한 번에 크게 그리면 PDFium이 일부를 말없이 빠뜨리는 일이 있다 (pdf.js 시험 파일 issue12295.pdf)."""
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
    """쪽을 그림으로 그리고, 가릴 곳을 검게 칠해 새 문서에 붙인다."""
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
        # 같은 줄에서 이어지는 글자는 사이 틈까지 한 번에 칠한다.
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


# ── 저장 ────────────────────────────────────────────────

def redact_bytes(scan: Callable[[str], Result], data: bytes, suffix: str, levels: Iterable[int] = (1, 2, 3), include_suspected: bool = True,
                 dpi: int = 200) -> tuple[Result, bytes]:
    suffix = _sniff(data, suffix.lower())
    if suffix in (".hwp", ".eml") or suffix not in REDACTABLE | {""}:
        hint = " 한글에서 hwpx로 저장한 뒤 다시 시도하세요" if suffix == ".hwp" else ""
        raise UnsupportedFile(f"{suffix} 파일은 원본 그대로 가릴 수 없습니다.{hint} (지원: {', '.join(sorted(REDACTABLE))})")
    read_bytes(data, suffix)  # 읽을 수 없는 파일이면 여기서 알기 쉬운 오류를 낸다
    job = _Job(scan, levels, include_suspected, dpi)
    how = _redact_pdf if suffix == ".pdf" else _redact_html if suffix in (".html", ".htm") else _redact_office if suffix in PIECES else _redact_text
    for last in (False, False, True):
        known = len(job.values)
        try:
            result, out = how(job, data, suffix)
            break
        except RedactionError:
            # 링크나 메모에서 뒤늦게 알게 된 값이 본문에도 있었을 수 있다. 아는 값을 가지고 처음부터 다시 한다.
            if last or len(job.values) == known:
                raise
            job.warnings, job.hidden, job.cells = [], 0, {}
        except (zipfile.BadZipFile, SyntaxError, KeyError, IndexError, OSError, ValueError) as e:
            if isinstance(e, UnsupportedFile):
                raise
            raise UnsupportedFile(f"{suffix} 파일을 고칠 수 없습니다. 일부가 손상되었을 수 있습니다 ({type(e).__name__})") from e
    result.warnings += job.warnings
    if job.hidden:
        result.warnings.append(f"화면에 보이지 않는 곳(링크, 변경 기록, 차트 자료 등)에서도 {job.hidden}곳을 가렸습니다")
    return result, out


def redact_file(scan: Callable[[str], Result], source: str | Path, output: str | Path, levels: Iterable[int] = (1, 2, 3), include_suspected: bool = True,
                overwrite: bool = False, dpi: int = 200) -> Result:
    source, output = Path(source), Path(output)
    if output.exists() and (output.samefile(source) or not overwrite):
        raise FileExistsError(f"이미 있는 파일입니다: {output}" if not output.samefile(source) else "원본에 덮어쓸 수 없습니다. 다른 이름을 지정하세요")
    data = source.read_bytes()
    kind = _sniff(data, source.suffix.lower())
    if kind != output.suffix.lower():
        raise ValueError(f"결과 파일의 확장자는 원본과 같아야 합니다: {kind or '(없음)'}")
    result, out = redact_bytes(scan, data, source.suffix, levels, include_suspected, dpi)
    # 쓰다가 멈춰도 반쪽짜리 파일이 남지 않게 한다.
    handle, temporary = tempfile.mkstemp(dir=output.parent, prefix=".finpii-")
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(out)
        os.replace(temporary, output)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return result
