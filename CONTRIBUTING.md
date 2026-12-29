# Contributing

[한국어](https://github.com/datakim/finpii/blob/main/CONTRIBUTING.ko.md)

Thank you for helping. You can write in English or Korean.

## One rule

**Never post real personal data** in issues, tests or commits. Keep the format and make up the values.

## Without code

- Report items that were missed or wrongly flagged.
- Tell us when a level or legal basis is wrong, with a source.

## With code

```bash
git clone https://github.com/datakim/finpii && cd finpii
uv run pytest
```

| File | Contents |
|---|---|
| `src/finpii/kr.py`, `sg.py`, `uk.py`, `us.py` | rules per country |
| `src/finpii/kr_profile.py` | Korean personal details: gender, education, family, religion, location and more |
| `src/finpii/english.py`, `common.py` | shared rules |
| `src/finpii/names.py`, `names_en.txt` | English names |
| `src/finpii/korean.py`, `korean.dat` | Korean words vs. names (built by `tools/make_korean.py`) |
| `src/finpii/tables.py` | column titles in tables |
| `src/finpii/thorough.py` | thorough mode |
| `src/finpii/files.py` | reading files |
| `src/finpii/redact.py` | masked copies of files |
| `src/finpii/policies/*.json` | levels and sources. Check for changes in the law: `python tools/check_sources.py` |
| `src/finpii/llm.py` | optional AI model |

1. Add the missed or wrong example as a test first.
2. Fix the rule. With weak evidence, return `suspected`, not `confirmed`.
3. Run the full tests and `benchmarks/` to check that false alarms did not grow. **Do not tune rules while looking at the test data.** Use the development split only.

To add a country, create a rule file and a policy JSON, then register them in `PACKS` and `THOROUGH` in `engine.py`. Cite a source for each level.

Please write code comments, messages and commit messages in English. Labels and reasons for Korean documents stay in Korean.

Contributions are licensed under Apache-2.0.
