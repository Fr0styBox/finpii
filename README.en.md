# finpii

[한국어](README.md)

A Python library that finds personal data in finance, e-commerce and crypto exchange documents and grades it from level 1 (most sensitive) to level 3. It covers **South Korea, Singapore and the United Kingdom**.

It finds numbers such as NRIC, NINO, cards and wallet addresses, and also context-dependent facts such as credit scores, loan balances, arrears, income and health conditions. The default mode uses rules only: no network access and no dependencies.

> finpii supports human review. It does not find all personal data and does not guarantee legal compliance.

## Usage

Not on PyPI yet. Install from the repository (Python 3.10+): `pip install .`

```python
from finpii import scan

r = scan("Name: Tan Wei Ming, NRIC S1234567D, credit score: 1920", country="sg")

r.level        # 1
r.confirmed    # enough evidence: format, check digit, label or context
r.suspected    # needs a person to check
r.redact()     # 'Name: [Name], NRIC [NRIC/FIN], credit score: [Credit score]'
```

```bash
finpii statement.txt --country uk --redact
```

`country` is `kr` (default), `sg` or `uk`. Command-line messages are currently in Korean; labels and reasons are in English for `sg` and `uk`.

## Levels

Korean levels follow the example table in the Korean privacy regulator's impact assessment guide (October 2025). **Singapore and UK law do not define such levels, so those are this project's own scheme.** Each item in the [policy files](src/finpii/policies) lists its legal basis and says whether it is `listed` in the source or `interpreted` by this project. Have your compliance team review them, and override levels with your own JSON policy if needed.

## Known limits

- Names are often missed: on 2,962 synthetic English finance documents, precision was 0.98 but recall only 0.33 (0.46 including suspected items).
- Accuracy for credit, health, e-commerce, crypto, and Singapore and UK national identifiers has only been checked with hand-written tests.
- Reads UTF-8 text only. Convert PDF, Word and images first.
- The optional LLM mode has been tested only against a fake server. It connects to local models unless you pass `allow_external=True`.

See the [Korean README](README.md) for LLM modes, custom policies and benchmark details.

## License

[Apache License 2.0](LICENSE)
