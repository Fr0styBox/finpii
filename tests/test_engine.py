import json
import random
import re
import time
import unicodedata

import pytest

from finpii import Policy, Rule, Scanner, Status, scan
from finpii.cli import main

DOC = "성명: 김민수\n연락처 010-1234-5678, 신용점수 742점\n고객번호 C00918273\n주문 123-456-789012"


def test_document_level_follows_the_most_sensitive_confirmed_item():
    assert scan(DOC).level == 1
    assert scan("성명: 김민수").level == 2
    r = scan("주문 123-456-789012")
    assert (r.level, r.potential_level) == (None, 1)


def test_offsets_match_the_original_text():
    for text in (DOC, unicodedata.normalize("NFD", DOC), "😀 " + DOC):
        r = scan(text)
        assert len(r.entities) == 5
        assert all(text[e.start:e.end] == e.text for e in r.entities)


def test_redact():
    r = scan(DOC)
    assert r.redact() == "성명: [이름]\n연락처 [전화번호], 신용점수 [신용평점·등급]\n고객번호 [고객·회원번호]\n주문 [계좌번호]"
    assert "123-456-789012" in r.redact(include_suspected=False)
    assert "C00918273" in r.redact(levels=(1, 2))


def test_values_do_not_leak_through_repr_or_default_json():
    r = scan(DOC)
    for out in (repr(r), json.dumps(r.to_dict(), ensure_ascii=False)):
        assert "김민수" not in out and "010-1234" not in out
    assert r.to_dict(include_text=True)["entities"][0]["text"] == "김민수"


def test_policy_override_and_file(tmp_path):
    p = Policy.builtin().override({"CUSTOMER_ID": {"level": 2}})
    e = scan("고객번호 C00918273", policy=p).entities[0]
    assert (e.level, e.grounds) == (2, "custom")
    assert Policy.builtin().types["CUSTOMER_ID"]["level"] == 3
    f = tmp_path / "p.json"
    f.write_text('{"id": "우리회사@1", "extends": "kr", "types": {"IP": {"level": 1}}}', encoding="utf-8")
    r = scan("IP 10.0.0.1", policy=Policy.load(f))
    assert (r.policy_id, r.level) == ("우리회사@1", 1)


def test_bad_policy_is_rejected():
    with pytest.raises(ValueError, match="level"):
        Policy.builtin().override({"IP": {"level": 4}})
    with pytest.raises(ValueError, match="basis|label"):
        Policy({"id": "x", "types": {"IP": {"level": 1}}})


def test_custom_rule():
    rule = Rule("LOAN_NO", re.compile(r"LN-\d{8}"), lambda m, c: (True, "대출번호 형식"), priority=99)
    with pytest.raises(ValueError, match="LOAN_NO"):
        Scanner(extra_rules=[rule])
    p = Policy.builtin().override({"LOAN_NO": {"label": "대출번호", "level": 1, "category": "신용정보/금융정보"}})
    assert Scanner(policy=p, extra_rules=[rule]).scan("LN-20240001").entities[0].label == "대출번호"


HOSTILE = ["", "\n", "1" * 50_000, "1-" * 25_000, "1 " * 25_000, "1억 " * 15_000, "a@" * 25_000, "가" * 50_000, "대출 " * 15_000,
           "서울 강남구 " * 8_000, "a." * 25_000 + "@", "1," * 25_000, "A" * 50_000, "Aa " * 16_000, "Tan Wei " * 6_000, "1 Aa " * 10_000,
           "bc1" * 16_000, "0x" * 25_000, "seed phrase " + "abc " * 12_000, "loan " * 10_000, "Mr. " * 12_000, "AB12 " * 10_000,
           "GB82 " * 10_000, "S1234567" * 6_000, "a-" * 25_000, "보유 1." * 10_000, "\n \t" * 15_000, "SW1A 1AA " * 5_000, "1 A St " * 8_000, "123-45-" * 8_000]


@pytest.mark.parametrize("country", ["kr", "sg", "uk", "us"])
@pytest.mark.parametrize("text", HOSTILE, ids=lambda t: repr(t[:12]))
def test_hostile_input_finishes_quickly(text, country):
    began = time.process_time()
    scan(text, country=country)
    assert time.process_time() - began < 5


@pytest.mark.parametrize("country", ["kr", "sg", "uk", "us"])
def test_every_policy_covers_its_rules_and_explains_levels(country):
    s = Scanner(country)
    used = {r.type for r in Scanner(country, thorough=True).rules}
    assert used == set(s.policy.types)  # no type without a rule, and no rule without a level
    assert s.policy.data["country"] == country and s.policy.data["sources"]
    assert all(t["basis"] for t in s.policy.types.values() if t["grounds"] == "listed")


def test_time_grows_linearly_with_many_items():
    def took(n):
        text = "성명: 김민수, 연락처 010-1234-5678, 대출 잔액 1억원, 카드 4111-1111-1111-1111\n" * n
        began = time.process_time()
        assert len(scan(text).entities) == 4 * n
        return time.process_time() - began
    took(100)
    assert took(8000) < took(1000) * 24  # about 8 times if linear, about 64 times if quadratic


def test_country_names():
    assert Scanner("US").country == "us"
    assert Scanner("KR").country == "kr"
    assert Scanner("GB").country == "uk"
    assert scan("Card 4111 1111 1111 1111", country="sg").redact() == "Card [Card number]"


def test_random_text_keeps_invariants():
    rng = random.Random(7)
    pieces = ["김민수", "님 ", "010-1234-5678", " ", "\n", "대출 ", "2억원", "Mr ", "Tan Wei Ming", "S1234567D", "QQ 12 34 56 C", "£1,200", "😀", "ㄱ",
              "카드 ", "4111-1111-1111-1111", "0.5 BTC", ",", "(", ")", "[", "주소 ", "서울 강남구 테헤란로 1", "é", "１２３", "\u1112\u1161\u11ab"]
    for _ in range(300):
        text = "".join(rng.choices(pieces, k=rng.randint(1, 25)))
        for country in ("kr", "sg", "uk", "us"):
            r = scan(text, country=country)
            assert all(text[e.start:e.end] == e.text and e.text for e in r.entities)
            assert all(a.end <= b.start for a, b in zip(r.entities, r.entities[1:]))
            assert all(e.level in (1, 2, 3) and e.label for e in r.entities)
            for e in r.confirmed:
                if len(e.text) > 8:
                    assert e.text not in r.redact() or text.count(e.text) > 1


def test_cli(tmp_path, capsys):
    f = tmp_path / "d.txt"
    f.write_text(DOC, encoding="utf-8")
    assert main([str(f), "--fail-on", "1"]) == 1
    out = capsys.readouterr().out
    assert "Document level: 1 " in out and "김민수" not in out
    assert main([str(f), "--redact"]) == 0
    assert "[이름]" in capsys.readouterr().out
    assert main([str(f), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["level"] == 1


@pytest.mark.parametrize("args", [["없는파일.txt"], ["--mode", "hybrid"], ["--mode", "llm", "--llm-model", "m", "--llm-url", "https://example.com/v1"]])
def test_cli_errors(args):
    with pytest.raises(SystemExit) as e:
        main(args)
    assert e.value.code == 2


def test_unknown_options():
    with pytest.raises(ValueError):
        Scanner(country="xx")
    with pytest.raises(ValueError):
        Scanner(mode="hybrid")
    assert Status("confirmed") is Status.CONFIRMED
