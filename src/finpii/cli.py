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
    p = argparse.ArgumentParser(prog="finpii", description="문서의 개인정보를 찾아 1~3등급으로 분류합니다.")
    p.add_argument("file", nargs="?", default="-", help="검사할 파일 (txt, csv, pdf, xlsx, docx, pptx, hwp, hwpx, html, eml 등). 생략하거나 -이면 표준 입력")
    p.add_argument("--country", choices=("kr", "sg", "uk", "us"), default="kr", help="문서의 나라 (기본: kr)")
    p.add_argument("--thorough", action="store_true", help="근거가 약한 후보도 모두 의심으로 표시 (덜 놓치지만 오탐이 늘어남)")
    out = p.add_mutually_exclusive_group()
    out.add_argument("--json", action="store_true", help="JSON으로 출력")
    out.add_argument("--redact", action="store_true", help="찾은 값을 가린 텍스트를 출력")
    out.add_argument("-o", "--output", metavar="파일", help="원본 서식을 살린 채 가려서 이 파일로 저장 (txt, csv, json, html, docx, xlsx, pptx, hwpx, pdf)")
    p.add_argument("--overwrite", action="store_true", help="--output 파일이 이미 있으면 바꿔 씀 (원본은 바꾸지 않음)")
    p.add_argument("--show-text", action="store_true", help="목록과 JSON에 찾은 원문을 포함")
    p.add_argument("--policy", help="등급 정책 JSON 파일")
    p.add_argument("--fail-on", type=int, choices=(1, 2, 3), help="이 등급 이상이 (의심 포함) 있으면 종료 코드 1")
    p.add_argument("--mode", choices=("rules", "hybrid", "llm"), default="rules")
    p.add_argument("--llm", help="쓸 AI 모델. 서비스/모델 형식 (예: ollama/qwen3:8b). 서비스: " + ", ".join(PROVIDERS))
    p.add_argument("--llm-model", help="--llm 대신, --llm-url과 함께 쓸 모델 이름")
    p.add_argument("--llm-url", default="http://localhost:11434/v1", help="OpenAI 호환 API 주소 (기본: 로컬 Ollama)")
    p.add_argument("--allow-external-llm", action="store_true", help="문서 일부를 외부 LLM으로 보내는 것을 허용")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        llm = None
        if args.mode != "rules":
            if not args.llm and not args.llm_model:
                parser.error("--mode hybrid/llm에는 --llm이 필요합니다")
            llm = ChatLLM.choose(args.llm, args.allow_external_llm) if args.llm else ChatLLM(args.llm_model, args.llm_url, os.environ.get("FINPII_LLM_API_KEY"), args.allow_external_llm)
        scanner = Scanner(args.country, policy=Policy.load(args.policy) if args.policy else None, mode=args.mode, llm=llm, thorough=args.thorough)
        if args.output:
            if args.file == "-":
                parser.error("--output에는 원본 파일이 필요합니다")
            result = scanner.redact_file(args.file, args.output, overwrite=args.overwrite)
            text = result.text
        else:
            document = read_bytes(sys.stdin.buffer.read(), "") if args.file == "-" else read_file(args.file)
            text = document.text
    except (OSError, ValueError, RedactionError) as e:
        parser.error(str(e))

    if args.output:
        print(f"저장함: {args.output}")
    else:
        result = scanner.scan(text)
        result.warnings[:0] = document.warnings
    if args.redact:
        sys.stdout.write(result.redact())
    elif args.json:
        print(json.dumps(result.to_dict(args.show_text), ensure_ascii=False, indent=2))
    else:
        level = f"{result.level}등급" if result.level else "해당 없음"
        print(f"문서 등급: {level}  (확정 {len(result.confirmed)}건, 의심 {len(result.suspected)}건, 정책 {result.policy_id})")
        for e in result.entities:
            line = text.count("\n", 0, e.start) + 1
            shown = f"  {e.text!r}" if args.show_text else ""
            mark = "확정" if e.status.value == "confirmed" else "의심"
            print(f"  {line}행 {e.level}등급 [{mark}] {e.label}{shown} - {e.reason}")
    for w in result.warnings:
        print(f"경고: {w}", file=sys.stderr)
    return int(bool(args.fail_on and result.potential_level and result.potential_level <= args.fail_on))


if __name__ == "__main__":
    sys.exit(main())
