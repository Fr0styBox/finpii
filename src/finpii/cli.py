from __future__ import annotations

import argparse
import json
import os
import sys

from .engine import Scanner
from .files import read_bytes, read_file
from .llm import PROVIDERS, ChatLLM
from .policy import Policy
from .redact import RedactionError


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="finpii", description="Find personal data in a document and grade it from level 1 (most sensitive) to 3.")
    p.add_argument("file", nargs="?", default="-", help="file to scan (txt, csv, pdf, xlsx, docx, pptx, hwp, hwpx, html, eml and more). Leave out or use - for standard input")
    p.add_argument("--country", choices=("kr", "sg", "uk", "us"), default="kr", help="country of the document (default: kr)")
    p.add_argument("--thorough", action="store_true", help="also report weak candidates as suspected (misses less, more false alarms)")
    out = p.add_mutually_exclusive_group()
    out.add_argument("--json", action="store_true", help="print the result as JSON")
    out.add_argument("--redact", action="store_true", help="print the text with what was found masked")
    out.add_argument("-o", "--output", metavar="FILE", help="save a masked copy with the original layout to this file (txt, csv, json, html, eml, docx, xlsx, pptx, hwpx, pdf)")
    p.add_argument("--overwrite", action="store_true", help="replace the --output file if it exists (the original is never changed)")
    p.add_argument("--show-text", action="store_true", help="include the original text in the list and the JSON")
    p.add_argument("--policy", help="JSON file with a level policy")
    p.add_argument("--fail-on", type=int, choices=(1, 2, 3), help="exit with code 1 if anything at this level or more sensitive is found, suspected items included")
    p.add_argument("--mode", choices=("rules", "hybrid", "llm"), default="rules")
    p.add_argument("--llm", help="AI model to use, as service/model (for example ollama/qwen3:8b). Services: " + ", ".join(PROVIDERS))
    p.add_argument("--llm-model", help="model name to use with --llm-url, instead of --llm")
    p.add_argument("--llm-url", default="http://localhost:11434/v1", help="address of an OpenAI-compatible API (default: local Ollama)")
    p.add_argument("--allow-external-llm", action="store_true", help="allow parts of the document to be sent to an outside LLM")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        llm = None
        if args.mode != "rules":
            if not args.llm and not args.llm_model:
                parser.error("--mode hybrid and --mode llm need --llm")
            llm = ChatLLM.choose(args.llm, args.allow_external_llm) if args.llm else ChatLLM(args.llm_model, args.llm_url, os.environ.get("FINPII_LLM_API_KEY"), args.allow_external_llm)
        scanner = Scanner(args.country, policy=Policy.load(args.policy) if args.policy else None, mode=args.mode, llm=llm, thorough=args.thorough)
        if args.output:
            if args.file == "-":
                parser.error("--output needs an input file")
            result = scanner.redact_file(args.file, args.output, overwrite=args.overwrite)
            text = result.text
        else:
            document = read_bytes(sys.stdin.buffer.read(), "") if args.file == "-" else read_file(args.file)
            text = document.text
    except (OSError, ValueError, RedactionError) as e:
        parser.error(str(e))

    if args.output:
        print(f"Saved: {args.output}")
    else:
        result = scanner.scan(text)
        result.warnings[:0] = document.warnings
    if args.redact:
        sys.stdout.write(result.redact())
    elif args.json:
        print(json.dumps(result.to_dict(args.show_text), ensure_ascii=False, indent=2))
    else:
        level = result.level or "none"
        print(f"Document level: {level}  ({len(result.confirmed)} confirmed, {len(result.suspected)} suspected, policy {result.policy_id})")
        for e in result.entities:
            line = text.count("\n", 0, e.start) + 1
            shown = f"  {e.text!r}" if args.show_text else ""
            print(f"  line {line}  level {e.level}  [{e.status.value}]  {e.label}{shown} - {e.reason}")
    for w in result.warnings:
        print(f"Warning: {w}", file=sys.stderr)
    return int(bool(args.fail_on and result.potential_level and result.potential_level <= args.fail_on))


if __name__ == "__main__":
    sys.exit(main())
