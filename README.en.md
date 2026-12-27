# finpii

[한국어](https://github.com/datakim/finpii/blob/main/README.md) · [PyPI](https://pypi.org/project/finpii/) · [Contributing](https://github.com/datakim/finpii/blob/main/CONTRIBUTING.md)

**A Python library that finds personal data in documents, grades how sensitive it is from level 1 to 3, and masks it.**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/datakim/finpii/main/docs/demo-en-dark.svg">
  <img alt="Loan notes with name, phone, SSN, credit score and customer number found and coloured by level" src="https://raw.githubusercontent.com/datakim/finpii/main/docs/demo-en-light.svg">
</picture>

Use it before you share a file, hand records to a vendor or send a document to an AI model.

- **Built for finance.** It finds SSNs, cards and account numbers, and also facts that need context, such as credit scores, loan balances, arrears and income. It covers e-commerce and crypto exchange documents too.
- **Every level has a source.** Each item lists the law or guideline behind its level.
- **It shows its doubts.** Clear matches are `confirmed`; unclear ones are `suspected`, for a person to check.
- **It reads files.** PDF, Excel, Word, PowerPoint, Korean HWP/HWPX and email.
- **Your documents stay on your machine.** The default mode uses rules only, with no network access.

It covers South Korea, Singapore, the United Kingdom and the United States.

> finpii supports human review. It does not find all personal data and does not guarantee legal compliance.

## How well does it work?

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/datakim/finpii/main/docs/benchmark-en-dark.svg">
  <img alt="Items fully masked: finpii thorough 96.3%, finpii default 88.7%, ko-pii 75.7%, maskingtape 57.5%" src="https://raw.githubusercontent.com/datakim/finpii/main/docs/benchmark-en-light.svg">
</picture>

| Korean, 28,142 documents | Fully masked | Precision | F1 |
|---|---|---|---|
| **finpii thorough** | **96.3%** | 57.2% | 0.718 |
| **finpii default** | **88.7%** | **98.2%** | **0.933** |
| ko-pii 1.32.0 | 75.7% | 72.1% | 0.735 |
| maskingtape 0.4.1 | 57.5% | 98.5% | 0.727 |

"Fully masked" means no character of the item is left visible. The documents were not used to write the rules, but they come from only 49 sentence templates; averaging by template gives the same ranking.

| English, 12,000 unseen finance documents (`us`) | Default | Thorough |
|---|---|---|
| All items fully masked | 67.1% | 84.4% |
| Name | 59.8% | 83.6% |
| Street address | 75.0% | 80.7% |
| SSN | 90.7% | 94.1% |
| Precision | 77.1% | 48.3% |

The English set contains many bare codes from bank messages, and many names and emails without labels, so real precision is higher than shown. We did not compare other tools on English.

The test sets were scored twice: the first run showed partly masked addresses, which we fixed using development data only.

**Known weak spots:** names and addresses in short human chat (47% of names found by default on the Korean KDPII set), and items checked only with hand-written tests: credit, health, e-commerce, crypto, and Singapore and UK national identifiers. Most of the data is synthetic, so test on your own documents first. See [benchmarks](https://github.com/datakim/finpii/tree/main/benchmarks) to reproduce.

## Get started

```bash
pip install finpii            # text, Excel, Word, PowerPoint, HWPX, email
pip install "finpii[files]"   # adds PDF and HWP
```

```python
from finpii import scan, scan_file

r = scan("Client name: John Carter, SSN 219-09-9999, FICO score 742", country="us")

r.level        # 1
r.confirmed    # enough evidence: format, check digit, label or context
r.suspected    # needs a person to check
r.redact()     # 'Client name: [Name], SSN [Social Security number], FICO score [Credit score]'

r = scan_file("statement.pdf", country="us", thorough=True)   # miss less, check more
r.warnings     # parts that could not be read, such as scanned pages
```

```bash
finpii statement.pdf --country uk --redact
```

`country` is `kr` (default), `sg`, `uk` or `us`. Command-line messages are in Korean; labels and reasons are in English for `sg`, `uk` and `us`.

`redact()` masks the extracted text, not the original file. Scanned pages need OCR first. Old Office formats, password-protected files and distribution-locked HWP files are not supported.

## How it works

1. **Shape:** match the format of numbers and words.
2. **Check:** verify check digits and dates (cards, IBAN, routing numbers, wallet addresses).
3. **Context:** read nearby labels, table column titles and whether a person is named close by. "Score 742" next to a name is confirmed; "scores above 700" is treated as a general condition.
4. **Level:** apply the country policy, which is a separate JSON file, so a change in the law does not touch the rules.

An optional LLM mode can judge the suspected items. It connects to local models unless you pass `allow_external=True`, and has been tested only against a fake server.

## Levels

Korean levels follow the example table in the Korean privacy regulator's impact assessment guide (October 2025). **Singapore, UK and US law do not define such levels, so those are this project's own scheme.** The US has no single federal privacy law; the `us` policy draws on CCPA, the GLBA Safeguards Rule, HIPAA de-identification and NIST SP 800-122, and does not cover other state laws. Each item in the [policy files](https://github.com/datakim/finpii/tree/main/src/finpii/policies) lists its basis and says whether it is `listed` in the source or `interpreted` by this project. Have your compliance team review them, and override levels with your own JSON policy if needed.

## Contributing

Everyone is welcome, with or without code. The most useful thing you can send is an example that finpii missed or got wrong: [open an issue](https://github.com/datakim/finpii/issues/new/choose). We would also like help with name and address recall, new countries, level sources, OCR, and masking inside the original file. See the [contributing guide](https://github.com/datakim/finpii/blob/main/CONTRIBUTING.md).

**Never put real personal data in issues or tests.**

## License

[Apache License 2.0](https://github.com/datakim/finpii/blob/main/LICENSE)
