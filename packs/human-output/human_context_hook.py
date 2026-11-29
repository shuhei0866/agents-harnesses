#!/usr/bin/env python3
"""Inject human context-boundary and optional UI delegation guidance on UserPromptSubmit."""

from __future__ import annotations

import argparse
import json
import sys

sys.dont_write_bytecode = True

MAX_STDIN_BYTES = 1024 * 1024

CORE_REMINDER = (
    "[人間への出力境界] ツールで読んだコード・設定・ログは人間には1文字も見えていない。"
    "内部ファイルやメモは圧縮してよいが、人間への返答では："
    "(1)前置きを省き冒頭2〜3文で「結論（全体数値と規模）・根本原因・推奨方針」を平易に言い切る、"
    "(2)「このディレクトリ/このケース」や設定キー・変数名・CLIフラグ・頼まれていないコマンド列・生パスリンクは出さず（識別子は平易な説明の後で最大1〜2個）、逆に現実の数値（全体と内訳・期限・制限秒数・別候補）と「素朴に動かすと何が壊れるか／復元不能になるか」の副作用は落とさず書く、"
    "(3)相談・確認は結果の差で比較して推奨1案を示し末尾に本人が即答できる運用上の問いを1文置き、調査報告でも末尾に本筋の直し方の優先順位を2文添える、"
    "(4)表と本文で同じ数値を繰り返さず通常の報告・相談は空白除き550〜800字目安に引き締め、未確認の留保は1〜2文に畳む。"
)

UI_DELEGATION_SUFFIX = (
    "新規画面・レイアウト変更・情報配置の見直しは自分でUI構造を設計せず、"
    "ui-by-gemini スキルで先にGeminiへ単体HTMLモックを作らせ、自分は組み込みに専念する（配置を変えない文言等の小修正は除く）。"
)


def drain_stdin() -> dict | None:
    try:
        raw = sys.stdin.buffer.read(MAX_STDIN_BYTES)
        while sys.stdin.buffer.read(65536):
            pass
    except OSError:
        return None
    if not raw or not raw.strip():
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except (ValueError, UnicodeError):
        return None


def build_reminder(*, with_ui_delegation: bool = True) -> str:
    if with_ui_delegation:
        return CORE_REMINDER + UI_DELEGATION_SUFFIX
    return CORE_REMINDER


def build_hook_output(payload: dict | None, *, with_ui_delegation: bool = True) -> dict:
    if isinstance(payload, dict):
        event = payload.get("hook_event_name")
        if isinstance(event, str) and event and event != "UserPromptSubmit":
            return {}
    return {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": build_reminder(with_ui_delegation=with_ui_delegation),
        }
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--no-ui-delegation",
        action="store_true",
        help="Omit the Gemini UI mockup delegation reminder sentence.",
    )
    args, _ = parser.parse_known_args(argv)
    payload = drain_stdin()
    out = build_hook_output(payload, with_ui_delegation=not args.no_ui_delegation)
    if out:
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
