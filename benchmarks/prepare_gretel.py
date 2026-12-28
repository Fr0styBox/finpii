"""Gretel 금융 문서에서 개발용과 평가용을 나눈다.

데이터: https://huggingface.co/datasets/gretelai/synthetic_pii_finance_multilingual (Apache-2.0)
이 데이터는 파일마다 나눈 기준이 달라 같은 문서가 여러 파일에 들어 있다. 규칙을 고치며 본 적이 있는 문서는 모두 개발용으로 두고,
한 번도 보지 않은 영어 문서에서 12,000건을 평가용으로 뽑는다.

  uv run --with pyarrow python benchmarks/prepare_gretel.py default_train.parquet default_test.parquet English_train.parquet 출력폴더
"""
import json
import random
import sys
from pathlib import Path

import pyarrow.parquet as pq


# countries.py에서 쓰는 유형. 여러 도구가 함께 지원하는 것만 채점한다.
KIND = {"name": "NAME", "first_name": "NAME", "last_name": "NAME", "email": "EMAIL", "phone_number": "PHONE", "street_address": "ADDRESS", "ssn": "NATIONAL_ID",
        "credit_card_number": "CARD", "iban": "ACCOUNT", "bban": "ACCOUNT", "date_of_birth": "BIRTH_DATE", "passport_number": "PASSPORT",
        "driver_license_number": "DRIVER_LICENSE", "ipv4": "IP", "ipv6": "IP"}


def kind(text, s):
    """'[Phone Number]' 같은 빈칸 표시와 숫자가 없는 번호는 실제 값이 아니라서 채점하지 않는다."""
    k, value = KIND.get(s["label"]), text[s["start"]:s["end"]]
    return None if not value or s["end"] > len(text) or "[" in value or k not in ("NAME", "ADDRESS", "EMAIL") and not any(c.isdigit() for c in value) else k


def english(path):
    rows = [{"text": r["generated_text"], "spans": json.loads(r["pii_spans"])} for r in pq.read_table(path).to_pylist() if r["language"] == "English"]
    for r in rows:
        for s in r["spans"]:
            s["kind"] = kind(r["text"], s)
    return rows


def sample(rows, seed):
    rows = list(rows)
    random.Random(seed).shuffle(rows)
    return {r["text"] for r in rows[:3000]}


train, test, extra = map(english, sys.argv[1:4])
seen = sample(train, 0) | sample(extra, 0) | sample(train, 7)  # 이전 버전까지 규칙을 고칠 때 본 문서
old_test = {r["text"] for r in test}                            # 이전 버전의 점수를 잰 문서
every = list({r["text"]: r for r in train + test + extra}.values())
fresh = [r for r in every if r["text"] not in seen and r["text"] not in old_test]
random.Random(20261228).shuffle(fresh)
out = Path(sys.argv[4])
for name, rows in (("en_test.json", fresh[:12000]), ("en_dev.json", [r for r in every if r["text"] in seen and r["text"] not in old_test] + fresh[12000:])):
    (out / name).write_text(json.dumps(rows), encoding="utf-8")
    print(name, len(rows))
