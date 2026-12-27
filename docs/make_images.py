"""README 그림을 만든다. 숫자는 benchmarks/masking.py의 결과를 옮긴 것이다.  python docs/make_images.py"""
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).parent
FONT = "font-family=\"-apple-system,'Apple SD Gothic Neo','Malgun Gothic','Noto Sans KR',Segoe UI,sans-serif\""
THEMES = {"light": dict(bg="#ffffff", ink="#191919", sub="#666666", axis="#c2c2c2", brand="#257de0", other="#c2c2c2", card="#f9f9f9", line="#e7e7e7"),
          "dark": dict(bg="#191919", ink="#efefef", sub="#9c9c9c", axis="#474747", brand="#338ced", other="#5c5c5c", card="#242424", line="#303030")}
LEVEL = {1: ("#dc3c3d", "#ffffff"), 2: ("#fbb315", "#0b0b0b"), 3: ("#257de0", "#ffffff")}

CHART = {
    "ko": ("개인정보 100개 중 완전히 가린 개수", "한국어 문서 28,142건, 개인정보 96,573개 (K-PII-Bench 평가용)",
           [("finpii 꼼꼼히 찾기", 96.3, 1), ("finpii 기본", 88.7, 1), ("ko-pii 1.32.0", 75.7, 0), ("maskingtape 0.4.1", 57.5, 0)]),
    "en": ("Items fully masked, out of 100", "28,142 Korean documents, 96,573 personal data items (K-PII-Bench test split)",
           [("finpii thorough", 96.3, 1), ("finpii default", 88.7, 1), ("ko-pii 1.32.0", 75.7, 0), ("maskingtape 0.4.1", 57.5, 0)]),
}


def text(x, y, s, size, fill, weight=400, anchor="start"):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-weight="{weight}" text-anchor="{anchor}">{escape(s)}</text>'


def svg(w, h, t, body, title):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" {FONT}><title>{escape(title)}</title>'
            f'<rect width="{w}" height="{h}" rx="12" fill="{t["bg"]}"/>{"".join(body)}</svg>\n')


def chart(lang, t):
    title, sub, rows = CHART[lang]
    left, width, body = 190, 470, []
    body += [text(28, 40, title, 19, t["ink"], 600), text(28, 63, sub, 13, t["sub"])]
    for i, (name, v, ours) in enumerate(rows):
        y, w = 88 + i * 40, width * v / 100
        body.append(text(left - 12, y + 16, name, 14, t["ink"], 600 if ours else 400, "end"))
        body.append(f'<path d="M{left} {y}h{w - 4:.1f}a4 4 0 0 1 4 4v14a4 4 0 0 1 -4 4h-{w - 4:.1f}z" fill="{t["brand"] if ours else t["other"]}"/>')
        body.append(text(left + w + 8, y + 16, f"{v}", 14, t["ink"], 600))
    body.append(f'<path d="M{left} 80v164" stroke="{t["axis"]}"/>')
    return svg(740, 262, t, body, title + ": " + ", ".join(f"{n} {v}" for n, v, _ in rows))


DEMO = {
    "ko": ("원본 문서", "finpii가 찾은 결과", "문서 등급  1등급",
           [[("대출 상담 기록", 0, "")], [("고객 ", 0, ""), ("김민수", 2, "이름"), (" (", 0, ""), ("010-1234-5678", 2, "전화번호"), (")", 0, "")],
            [("신용점수 ", 0, ""), ("742점", 1, "신용점수"), (", 대출 잔액 ", 0, ""), ("3,000만원", 1, "대출정보")],
            [("고객번호 ", 0, ""), ("C-10293", 3, "고객번호")], [("상담일 2026-12-20, 담당 부서 여신팀", 0, "")]],
           ["1등급  가장 민감", "2등급", "3등급"]),
    "en": ("Original", "What finpii finds", "Document level  1",
           [[("Loan consultation notes", 0, "")], [("Client name: ", 0, ""), ("John Carter", 2, "Name"), (", ", 0, ""), ("212-555-0142", 2, "Phone")],
            [("SSN ", 0, ""), ("219-09-9999", 1, "SSN"), (", FICO score ", 0, ""), ("742", 1, "Credit score")],
            [("Customer ID ", 0, ""), ("C-10293", 3, "Customer no.")], [("Offer for customers with a score above 700", 0, "")]],
           ["Level 1  most sensitive", "Level 2", "Level 3"]),
}


def width(s, size):
    return sum(size * (0.92 if ord(c) > 0x1100 else 0.3 if c in " .,:()-1" else 0.55) for c in s)


def demo(lang, t):
    left, right, level, lines, legend = DEMO[lang]
    body = []
    for x, head in ((20, left), (420, right)):
        body.append(f'<rect x="{x}" y="20" width="380" height="248" rx="10" fill="{t["card"]}" stroke="{t["line"]}"/>')
        body.append(text(x + 20, 50, head, 13, t["sub"], 600))
    body.append(text(780, 50, level, 13, t["ink"], 700, "end"))
    for i, line in enumerate(lines):
        y = 88 + i * 38
        body.append(text(40, y, "".join(s for s, _, _ in line), 14.5, t["ink"]))
        x = 440.0
        for s, lv, label in line:
            if lv:
                bg, fg = LEVEL[lv]
                w = width(label, 13) + 16
                body.append(f'<rect x="{x:.0f}" y="{y - 17}" width="{w:.0f}" height="24" rx="6" fill="{bg}"/>')
                body.append(text(round(x + w / 2), y, label, 13, fg, 600, "middle"))
                x += w + 3
            else:
                body.append(f'<text x="{x:.0f}" y="{y}" font-size="14.5" fill="{t["ink"]}" xml:space="preserve">{escape(s)}</text>')
                x += width(s, 14.5)
    x = 20
    for lv, name in enumerate(legend, 1):
        body.append(f'<rect x="{x}" y="284" width="12" height="12" rx="3" fill="{LEVEL[lv][0]}"/>' + text(x + 18, 295, name, 12.5, t["sub"]))
        x += width(name, 12.5) + 44
    return svg(820, 312, t, body, f"{left} / {right}")


for lang in ("ko", "en"):
    for mode, theme in THEMES.items():
        (HERE / f"benchmark-{lang}-{mode}.svg").write_text(chart(lang, theme), encoding="utf-8")
        (HERE / f"demo-{lang}-{mode}.svg").write_text(demo(lang, theme), encoding="utf-8")
