# 기여 안내

[English](https://github.com/datakim/finpii/blob/main/CONTRIBUTING.md)

도움을 주셔서 고맙습니다. 한국어와 영어 모두 괜찮습니다.

## 먼저 지켜 주세요

**실제 개인정보를 올리지 마세요.** 이슈, 테스트, 커밋 모두 해당합니다. 형식은 그대로 두고 값만 지어내 주세요.

## 코드 없이 돕기

- 놓친 예, 잘못 찾은 예를 이슈로 알려 주세요.
- 등급이나 법적 근거가 틀렸다면 출처와 함께 알려 주세요.

## 코드로 돕기

```bash
git clone https://github.com/datakim/finpii && cd finpii
uv run pytest
```

| 파일 | 내용 |
|---|---|
| `src/finpii/kr.py`, `sg.py`, `uk.py`, `us.py` | 나라별 규칙 |
| `src/finpii/kr_profile.py` | 성별·학력·가족·종교·위치 등 신상 항목 |
| `src/finpii/english.py`, `common.py` | 함께 쓰는 규칙 |
| `src/finpii/names.py`, `names_en.txt` | 영어 이름 찾기와 이름 목록 |
| `src/finpii/korean.py`, `korean.dat` | 한국어 일상어와 이름 가리기 (`tools/make_korean.py`로 만듦) |
| `src/finpii/tables.py` | 표의 열 제목으로 찾기 |
| `src/finpii/thorough.py` | 꼼꼼히 찾기 |
| `src/finpii/files.py` | 파일에서 텍스트 뽑기 |
| `src/finpii/redact.py` | 서식 그대로 가려서 저장하기 |
| `src/finpii/policies/*.json` | 등급과 근거. 법령 개정 확인: `python tools/check_sources.py` |
| `src/finpii/llm.py` | AI 모델 연결 |

1. 놓친 예나 오탐을 먼저 테스트로 추가합니다.
2. 규칙을 고칩니다. 근거가 부족하면 확정 대신 의심으로 둡니다.
3. 오탐이 늘지 않았는지 전체 테스트와 `benchmarks/`로 확인합니다. **평가용 데이터를 보면서 규칙을 고치지 마세요.** 개발용만 쓰세요.

새 나라를 추가하려면 규칙 파일과 정책 JSON을 만들고 `engine.py`의 `PACKS`와 `THOROUGH`에 등록합니다. 등급마다 근거 조항을 적어 주세요.

코드 주석, 안내 메시지, 커밋 메시지는 영어로 적어 주세요. 한국 문서의 항목 이름과 이유는 한국어로 둡니다.

보내 주신 내용에는 이 저장소의 Apache-2.0 라이선스가 적용됩니다.
