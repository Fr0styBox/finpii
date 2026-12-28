# Contributing / 기여 안내

도움을 주셔서 고맙습니다. 한국어와 영어 모두 괜찮습니다. Korean and English are both welcome.

## One rule / 먼저 지켜 주세요

**실제 개인정보를 올리지 마세요.** 이슈, 테스트, 커밋 모두 해당합니다. 형식은 그대로 두고 값만 지어내 주세요.
**Never post real personal data** in issues, tests or commits. Keep the format and make up the values.

## Without code / 코드 없이 돕기

- 놓친 예, 잘못 찾은 예를 이슈로 알려 주세요. / Report items that were missed or wrongly flagged.
- 등급이나 법적 근거가 틀렸다면 출처와 함께 알려 주세요. / Tell us when a level or legal basis is wrong, with a source.

## With code / 코드로 돕기

```bash
git clone https://github.com/datakim/finpii && cd finpii
uv run pytest
```

| 파일 / File | 내용 / Contents |
|---|---|
| `src/finpii/kr.py`, `sg.py`, `uk.py`, `us.py` | 나라별 규칙 / rules per country |
| `src/finpii/kr_profile.py` | 성별·학력·가족·종교·위치 등 신상 항목 / Korean personal details |
| `src/finpii/english.py`, `common.py` | 함께 쓰는 규칙 / shared rules |
| `src/finpii/names.py`, `names_en.txt` | 영어 이름 찾기와 이름 목록 / English names |
| `src/finpii/korean.py`, `korean.dat` | 한국어 일상어와 이름 가리기 / Korean words vs. names (`tools/make_korean.py`) |
| `src/finpii/tables.py` | 표의 열 제목으로 찾기 / column titles in tables |
| `src/finpii/thorough.py` | 꼼꼼히 찾기 / thorough mode |
| `src/finpii/files.py` | 파일에서 텍스트 뽑기 / file reading |
| `src/finpii/redact.py` | 서식 그대로 가려서 저장하기 / masked copies of files |
| `src/finpii/policies/*.json` | 등급과 근거 / levels and sources. 법령 개정 확인 / check for changes: `python tools/check_sources.py` |
| `src/finpii/llm.py` | AI 모델 연결 / optional AI model |

1. 놓친 예나 오탐을 먼저 테스트로 추가합니다. / Add the missed or wrong example as a test first.
2. 규칙을 고칩니다. 근거가 부족하면 확정 대신 의심으로 둡니다. / Fix the rule. With weak evidence, return `suspected`, not `confirmed`.
3. 오탐이 늘지 않았는지 전체 테스트와 `benchmarks/`로 확인합니다. **평가용 데이터를 보면서 규칙을 고치지 마세요.** 개발용만 쓰세요. / Check with the full tests and `benchmarks/`. Tune on the development split only, never on the test split.

새 나라를 추가하려면 규칙 파일과 정책 JSON을 만들고 `engine.py`의 `PACKS`와 `THOROUGH`에 등록합니다. 등급마다 근거 조항을 적어 주세요.
To add a country, create a rule file and a policy JSON, then register them in `PACKS` and `THOROUGH` in `engine.py`. Cite a source for each level.

보내 주신 내용에는 이 저장소의 Apache-2.0 라이선스가 적용됩니다. / Contributions are licensed under Apache-2.0.
