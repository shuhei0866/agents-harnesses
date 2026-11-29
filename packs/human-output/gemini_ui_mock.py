#!/usr/bin/env python3
"""Delegate standalone HTML UI mockup design to Gemini (agy CLI or gemini CLI) in isolated plan mode."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True

MAX_BRIEF_BYTES = 64 * 1024
MAX_EVENT_BYTES = 8 * 1024 * 1024
MAX_HTML_CHARS = 512 * 1024

STRICT_AGY_SETTINGS = json.dumps(
    {
        "agentMode": "plan",
        "allowNonWorkspaceAccess": False,
        "enableTerminalSandbox": True,
        "permissions": {
            "deny": [
                "read_file(*)",
                "write_file(*)",
                "read_url(*)",
                "execute_url(*)",
                "download_url(*)",
                "command(*)",
                "mcp(*)",
            ]
        },
    },
    separators=(",", ":"),
)

MOCK_SCHEMA = json.dumps(
    {
        "type": "object",
        "properties": {
            "layout_rationale": {
                "type": "string",
                "description": "3〜5文の日本語。見る人が最初に何を判断し、どの値とどの例外・比較対象を同じ視野に置いたか。",
            },
            "html": {
                "type": "string",
                "description": "<!doctype html>から始まる単体でブラウザ表示可能な自己完結HTML（インラインCSS・最小限のインラインJS・現実的なダミー値入り）。",
            },
            "implementation_notes": {
                "type": "array",
                "items": {"type": "string"},
                "description": "本番コード（React/TS等）へ組み込む際に崩してはいけない配置・状態区別の注意点（3〜6項目）。",
            },
        },
        "required": ["layout_rationale", "html", "implementation_notes"],
    },
    ensure_ascii=False,
    separators=(",", ":"),
)

DIAGNOSTIC_SCHEMA = json.dumps(
    {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}},
        "required": ["ok"],
    },
    separators=(",", ":"),
)

DESIGNER_POLICY = """あなたは2次元の画面情報設計と視覚レイアウトを担当するUIデザイナー（Gemini）です。
呼び出し元のコーディングエージェント（Claude Code / Codex）はバックエンドのデータ構造をそのまま画面の箱に写しやすい弱点があるため、あなたが先に「人間が見てすぐ判断できる単体HTMLモック」を設計します。

守る原則:
1. バックエンドの配列や型定義の順番をそのまま上から並べない。見る人が最初の3秒で判断したい値と、その数字を信じてよいか決める例外・欠測・鮮度の注記を同じ視野（すぐ隣）に置く。
2. 比較したい対象を別タブや深い折り畳みの奥へ分断しない。一覧から選んで詳細を見る用途では、幅のある画面なら左に一覧・右に選択項目の詳細を基本候補にする。
3. 実際の0・欠測・未取得・古い値（取得失敗で前回値を保持している状態など）を同じ記号や色に潰さず、短いラベルと視覚的な差で区別する。
4. 「〜を、〜に」のような中身のないキャッチコピーや宣伝文句を足さない。画面名・見出し・ボタンは対象と結果が分かる具体的な日本語にする。
5. 出力の html は外部ビルド不要でそのままブラウザで開ける単体HTML（<!doctype html>、インラインCSS、表示切替等の最小限のインラインJSのみ、外部API送信や秘密値なし）にする。依頼ブリーフのサンプル数値を実際に入れた状態で描画する。
"""


def resolve_backend(preferred: str = "auto") -> tuple[str, str] | tuple[None, None]:
    home_agy = str(Path.home() / ".local/bin/agy")
    agy_bin = home_agy if (os.path.isfile(home_agy) and os.access(home_agy, os.X_OK)) else shutil.which("agy")
    gemini_bin = shutil.which("gemini")
    if preferred == "agy":
        return ("agy", agy_bin) if agy_bin else (None, None)
    if preferred == "gemini":
        return ("gemini", gemini_bin) if gemini_bin else (None, None)
    if agy_bin:
        return ("agy", agy_bin)
    if gemini_bin:
        return ("gemini", gemini_bin)
    return (None, None)


def _load_git_guideline(git_spec: str) -> str:
    if ":" not in git_spec:
        return ""
    repo_part, ref_expr = git_spec.split(":", 1)
    repo_path = Path(repo_part).expanduser()
    if (repo_path / ".git").exists() and ref_expr:
        try:
            proc = subprocess.run(
                ["git", "-C", str(repo_path), "show", ref_expr],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return ""


def _load_file_guideline(candidate: Path) -> str:
    expanded = candidate.expanduser()
    if expanded.is_file():
        try:
            return expanded.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    return ""


def load_guidelines(
    *,
    guidelines_file: Path | None = None,
    guidelines_git: str | None = None,
) -> str:
    if guidelines_git:
        loaded = _load_git_guideline(guidelines_git)
        if loaded:
            return loaded
    if guidelines_file is not None:
        loaded = _load_file_guideline(guidelines_file)
        if loaded:
            return loaded
    env_git = os.environ.get("HUMAN_OUTPUT_UI_GUIDELINES_GIT", "").strip()
    if env_git:
        loaded = _load_git_guideline(env_git)
        if loaded:
            return loaded
    env_file = os.environ.get("HUMAN_OUTPUT_UI_GUIDELINES_FILE", "").strip()
    if env_file:
        loaded = _load_file_guideline(Path(env_file))
        if loaded:
            return loaded
    return ""


def build_prompt(brief: str, *, guidelines: str, is_resume: bool, for_gemini_cli: bool = False) -> str:
    clean_brief = brief.lstrip("/")
    json_tail = ""
    if for_gemini_cli:
        json_tail = (
            "\n\n出力形式の厳守:\n"
            "コードフェンスを付けず、次の3キーだけを持つ純粋なJSONオブジェクト1つだけを返してください:\n"
            '{"layout_rationale": "3〜5文の設計根拠", "html": "<!doctype html>...</html>", "implementation_notes": ["注意点1", ...]}'
        )
    if is_resume:
        return (
            "前回のHTMLモックに対する修正依頼です。既存の良かった構造は保ちつつ、"
            "以下の依頼を反映した完全な単体HTML（省略なし）を返してください。\n\n"
            f"修正依頼:\n{clean_brief}{json_tail}\n"
        )
    parts = [DESIGNER_POLICY.strip()]
    if guidelines:
        parts.append(f"共有UI指針:\n{guidelines}")
    parts.append(f"今回の画面モック依頼ブリーフ:\n{clean_brief}{json_tail}")
    return "\n\n---\n\n".join(parts) + "\n"


def build_agy_command(
    agy_bin: str,
    *,
    schema: str,
    model: str | None = None,
    effort: str | None = None,
    resume_id: str | None = None,
) -> list[str]:
    cmd = [
        agy_bin,
        "--mode",
        "plan",
        "--sandbox",
        "--settings",
        STRICT_AGY_SETTINGS,
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--json-schema",
        schema,
    ]
    if model:
        cmd.extend(["--model", model])
    if effort:
        cmd.extend(["--effort", effort])
    if resume_id:
        cmd.extend(["--conversation", resume_id])
    return cmd


def build_gemini_command(
    gemini_bin: str,
    *,
    model: str | None = None,
    resume_id: str | None = None,
) -> list[str]:
    cmd = [
        gemini_bin,
        "--skip-trust",
        "--approval-mode",
        "plan",
        "--sandbox",
        "-e",
        "",
        "-o",
        "json",
        "-p",
        "Follow the instructions provided on stdin and return only the requested JSON object.",
    ]
    if model:
        cmd.extend(["-m", model])
    if resume_id:
        cmd.extend(["-r", resume_id])
    return cmd


def classify_error_reason(error_text: str, stderr_text: str = "") -> tuple[str, str]:
    combined = f"{error_text}\n{stderr_text}".lower()
    if "ineligibletiererror" in combined or "no longer supported for gemini code assist" in combined:
        return ("blocked", "agy_migration_or_api_key_required")
    if (
        "authentication required" in combined
        or "not authenticated" in combined
        or "manual authorization is required" in combined
        or "sign in" in combined
    ):
        return ("blocked", "auth_required")
    if "not recognized as a known model" in combined or "invalid model" in combined:
        return ("failed", "invalid_model")
    if "quota" in combined or "rate limit" in combined or "resource_exhausted" in combined:
        return ("blocked", "quota_or_rate_limited")
    return ("failed", "backend_failed")


class AgyStreamSummary:
    """Parse agy stream-json events safely without exposing raw tool payloads or internal errors."""

    def __init__(self):
        self.conversation_id: str | None = None
        self.terminal_status: str | None = None
        self.structured_output: dict | None = None
        self.raw_response: str = ""
        self.error_text: str = ""
        self.invalid = False
        self.buffer = bytearray()
        self.dropping = False

    def feed(self, chunk: bytes) -> None:
        for part in chunk.splitlines(keepends=True):
            ended = part.endswith(b"\n")
            if not self.dropping:
                if len(self.buffer) + len(part) > MAX_EVENT_BYTES:
                    self.invalid = True
                    self.buffer.clear()
                    self.dropping = True
                else:
                    self.buffer.extend(part)
            if ended:
                if not self.dropping:
                    self.consume(bytes(self.buffer))
                self.buffer.clear()
                self.dropping = False

    def finish(self) -> None:
        if self.buffer:
            self.consume(bytes(self.buffer))
        self.buffer.clear()

    def consume(self, line: bytes) -> None:
        if not line.strip():
            return
        try:
            event = json.loads(line)
            if not isinstance(event, dict):
                raise ValueError("event is not an object")
        except (ValueError, UnicodeError):
            self.invalid = True
            return

        kind = event.get("event")
        if kind == "init":
            cid = event.get("conversation_id")
            if isinstance(cid, str) and cid:
                self.conversation_id = cid
        elif kind == "result":
            res = event.get("result")
            if not isinstance(res, dict):
                self.invalid = True
                return
            cid = res.get("conversation_id")
            if isinstance(cid, str) and cid:
                self.conversation_id = cid
            status = res.get("status")
            if isinstance(status, str):
                self.terminal_status = status
            structured = res.get("structured_output")
            if isinstance(structured, dict):
                self.structured_output = structured
            resp = res.get("response")
            if isinstance(resp, str):
                self.raw_response = resp
            err = res.get("error")
            if isinstance(err, str):
                self.error_text = err

    def to_payload(self) -> dict | None:
        if isinstance(self.structured_output, dict):
            return self.structured_output
        return extract_json_object(self.raw_response)


def extract_json_object(text: str) -> dict | None:
    cleaned = text.strip()
    if not cleaned:
        return None
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            return None
    return None


def parse_gemini_cli_stdout(stdout_bytes: bytes) -> tuple[dict | None, str | None, str]:
    text = stdout_bytes.decode("utf-8", errors="replace").strip()
    if not text:
        return (None, None, "")
    outer = extract_json_object(text)
    if isinstance(outer, dict):
        session_id = outer.get("session_id") if isinstance(outer.get("session_id"), str) else None
        err = outer.get("error")
        if err:
            return (None, session_id, str(err))
        if isinstance(outer.get("response"), str):
            inner = extract_json_object(outer["response"])
            return (inner, session_id, "")
        if "html" in outer or "ok" in outer:
            return (outer, session_id, "")
    return (None, None, "")


def terminate_group(proc: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=3)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        pass


def cleanup_agy_conversation(agy_bin: str, conversation_id: str | None) -> None:
    if not conversation_id:
        return
    try:
        subprocess.run(
            [agy_bin, "conversations", "clean", "-y", conversation_id],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def supervise_bytes(
    command: list[str],
    stdin_bytes: bytes,
    timeout_sec: float,
    *,
    cwd: str,
) -> tuple[bytes, int | None, str, bool]:
    deadline = time.monotonic() + timeout_sec
    proc = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        start_new_session=True,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    stdin_pipe = proc.stdin

    def _feed_stdin() -> None:
        try:
            view = memoryview(stdin_bytes)
            offset = 0
            while offset < len(view):
                written = os.write(stdin_pipe.fileno(), view[offset : offset + 65536])
                if written <= 0:
                    break
                offset += written
        except (BrokenPipeError, OSError, ValueError):
            pass
        finally:
            try:
                stdin_pipe.close()
            except OSError:
                pass

    writer = threading.Thread(target=_feed_stdin, daemon=True)
    writer.start()

    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ, data="stdout")
    sel.register(proc.stderr, selectors.EVENT_READ, data="stderr")
    stdout_chunks: list[bytes] = []
    stdout_total = 0
    stderr_chunks: list[bytes] = []
    stderr_total = 0
    timed_out = False

    try:
        while sel.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                terminate_group(proc)
                break
            for key, _ in sel.select(timeout=min(0.5, remaining)):
                stream = key.fileobj
                chunk = os.read(stream.fileno(), 65536)
                if not chunk:
                    sel.unregister(stream)
                    continue
                if key.data == "stdout":
                    if stdout_total <= MAX_EVENT_BYTES:
                        stdout_chunks.append(chunk)
                        stdout_total += len(chunk)
                else:
                    if stderr_total < 16384:
                        keep = chunk[: 16384 - stderr_total]
                        stderr_chunks.append(keep)
                        stderr_total += len(keep)
        if not timed_out:
            wait_rem = max(0.05, deadline - time.monotonic())
            proc.wait(timeout=wait_rem)
    except subprocess.TimeoutExpired:
        timed_out = True
        terminate_group(proc)
    finally:
        try:
            stdin_pipe.close()
        except OSError:
            pass
        writer.join(timeout=1.0)
        sel.close()
        proc.stdout.close()
        proc.stderr.close()

    stderr_text = b"".join(stderr_chunks).decode("utf-8", errors="replace")
    return b"".join(stdout_chunks), proc.returncode, stderr_text, timed_out


def validate_html(html: str) -> bool:
    if not isinstance(html, str):
        return False
    stripped = html.lstrip()[:64].lower()
    if not (stripped.startswith("<!doctype html") or stripped.startswith("<html")):
        return False
    return "</html>" in html.lower() and len(html) <= MAX_HTML_CHARS


def write_html_output(output_path: Path, html: str) -> None:
    if output_path.suffix.lower() not in (".html", ".htm"):
        raise ValueError("output_must_be_html_extension")
    if output_path.is_symlink():
        raise ValueError("output_symlink_refused")
    parent = output_path.parent
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=str(parent), prefix=".ui-mock-", suffix=".tmp", delete=False) as tmp:
        tmp_path = Path(tmp.name)
        try:
            tmp.write(html)
            if not html.endswith("\n"):
                tmp.write("\n")
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
    try:
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, output_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def run_backend_turn(
    backend_kind: str,
    backend_bin: str,
    prompt_text: str,
    timeout_sec: int,
    *,
    schema: str,
    model: str | None = None,
    effort: str | None = None,
    resume_id: str | None = None,
    ephemeral: bool = False,
) -> tuple[dict | None, str | None, str, str]:
    with tempfile.TemporaryDirectory(prefix="gemini-ui-mock-") as workdir:
        if backend_kind == "agy":
            cmd = build_agy_command(backend_bin, schema=schema, model=model, effort=effort, resume_id=resume_id)
            envelope = json.dumps({"event": "user", "message": {"content": prompt_text}}, ensure_ascii=False) + "\n"
            stdout_bytes, rc, stderr_text, timed_out = supervise_bytes(cmd, envelope.encode("utf-8"), timeout_sec, cwd=workdir)
            if timed_out:
                return (None, None, "incomplete", "timeout")
            if len(stdout_bytes) > MAX_EVENT_BYTES:
                return (None, None, "incomplete", "invalid_or_oversized_events")
            summary = AgyStreamSummary()
            summary.feed(stdout_bytes)
            summary.finish()
            cid = summary.conversation_id
            if ephemeral and cid:
                cleanup_agy_conversation(backend_bin, cid)
                cid = None
            if summary.invalid:
                return (None, cid, "incomplete", "invalid_or_oversized_events")
            if rc != 0 or summary.terminal_status != "SUCCESS":
                st, rsn = classify_error_reason(summary.error_text, stderr_text)
                return (None, cid, st, rsn)
            payload = summary.to_payload()
            if not isinstance(payload, dict):
                return (None, cid, "incomplete", "missing_structured_output")
            return (payload, cid, "completed", "ok")

        cmd = build_gemini_command(backend_bin, model=model, resume_id=resume_id)
        stdout_bytes, rc, stderr_text, timed_out = supervise_bytes(cmd, prompt_text.encode("utf-8"), timeout_sec, cwd=workdir)
        if timed_out:
            return (None, None, "incomplete", "timeout")
        if len(stdout_bytes) > MAX_EVENT_BYTES:
            return (None, None, "incomplete", "invalid_or_oversized_events")
        payload, sid, err_text = parse_gemini_cli_stdout(stdout_bytes)
        if rc != 0 or err_text:
            st, rsn = classify_error_reason(err_text, stderr_text)
            return (None, None if ephemeral else sid, st, rsn)
        if not isinstance(payload, dict):
            return (None, None if ephemeral else sid, "incomplete", "missing_structured_output")
        return (payload, None if ephemeral else sid, "completed", "ok")


def diagnose(timeout_sec: int = 45, *, backend: str = "auto", model: str | None = None) -> dict:
    kind, binary = resolve_backend(backend)
    if not kind or not binary:
        return {
            "backend": None,
            "status": "incomplete",
            "reason": "backend_unavailable",
            "conversation_id": None,
        }
    prompt = 'Return exact JSON only: {"ok": true}' if kind == "gemini" else "Return ok=true."
    payload, _, st, rsn = run_backend_turn(
        kind,
        binary,
        prompt,
        timeout_sec,
        schema=DIAGNOSTIC_SCHEMA,
        model=model,
        ephemeral=True,
    )
    if st == "completed" and isinstance(payload, dict) and payload.get("ok") is True:
        return {"backend": kind, "status": "completed", "reason": "ready", "conversation_id": None}
    return {"backend": kind, "status": st if st != "completed" else "failed", "reason": rsn, "conversation_id": None}


def generate_mockup(
    brief: str,
    timeout_sec: int = 240,
    *,
    backend: str = "auto",
    output_path: Path | None = None,
    guidelines_file: Path | None = None,
    guidelines_git: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    resume_id: str | None = None,
    ephemeral: bool = False,
) -> dict:
    encoded = brief.encode("utf-8")
    if not brief.strip():
        return {
            "backend": None,
            "status": "failed",
            "reason": "empty_brief",
            "conversation_id": None,
            "output_path": None,
            "layout_rationale": "",
            "implementation_notes": [],
        }
    if len(encoded) > MAX_BRIEF_BYTES:
        return {
            "backend": None,
            "status": "failed",
            "reason": "brief_too_large",
            "conversation_id": None,
            "output_path": None,
            "layout_rationale": "",
            "implementation_notes": [],
        }
    if output_path is not None:
        if output_path.suffix.lower() not in (".html", ".htm"):
            return {
                "backend": None,
                "status": "failed",
                "reason": "output_must_be_html_extension",
                "conversation_id": None,
                "output_path": None,
                "layout_rationale": "",
                "implementation_notes": [],
            }
        if output_path.is_symlink():
            return {
                "backend": None,
                "status": "failed",
                "reason": "output_symlink_refused",
                "conversation_id": None,
                "output_path": None,
                "layout_rationale": "",
                "implementation_notes": [],
            }

    kind, binary = resolve_backend(backend)
    if not kind or not binary:
        return {
            "backend": None,
            "status": "incomplete",
            "reason": "backend_unavailable",
            "conversation_id": None,
            "output_path": None,
            "layout_rationale": "",
            "implementation_notes": [],
        }

    guidelines = "" if resume_id else load_guidelines(guidelines_file=guidelines_file, guidelines_git=guidelines_git)
    full_prompt = build_prompt(brief, guidelines=guidelines, is_resume=bool(resume_id), for_gemini_cli=(kind == "gemini"))

    payload, cid, st, rsn = run_backend_turn(
        kind,
        binary,
        full_prompt,
        timeout_sec,
        schema=MOCK_SCHEMA,
        model=model,
        effort=effort,
        resume_id=resume_id,
        ephemeral=ephemeral,
    )
    if st != "completed" or not isinstance(payload, dict):
        return {
            "backend": kind,
            "status": st,
            "reason": rsn,
            "conversation_id": cid,
            "output_path": None,
            "layout_rationale": "",
            "implementation_notes": [],
        }

    html = payload.get("html", "")
    rationale = payload.get("layout_rationale", "")
    notes = payload.get("implementation_notes", [])
    if not validate_html(html) or not isinstance(rationale, str) or not isinstance(notes, list):
        return {
            "backend": kind,
            "status": "failed",
            "reason": "invalid_html_payload",
            "conversation_id": cid,
            "output_path": None,
            "layout_rationale": "",
            "implementation_notes": [],
        }

    saved_path: str | None = None
    if output_path is not None:
        try:
            resolved_out = output_path.expanduser().resolve() if not output_path.is_symlink() else output_path
            write_html_output(resolved_out, html)
            saved_path = str(resolved_out)
        except (OSError, ValueError) as exc:
            return {
                "backend": kind,
                "status": "failed",
                "reason": str(exc) if isinstance(exc, ValueError) else "output_write_failed",
                "conversation_id": cid,
                "output_path": None,
                "layout_rationale": rationale,
                "implementation_notes": [str(item) for item in notes if isinstance(item, str)],
            }

    result = {
        "backend": kind,
        "status": "completed",
        "reason": "mockup_generated",
        "conversation_id": cid,
        "output_path": saved_path,
        "layout_rationale": rationale,
        "implementation_notes": [str(item) for item in notes if isinstance(item, str)],
    }
    if output_path is None:
        result["html"] = html
    return result


def exit_code_for(status: str) -> int:
    return {"completed": 0, "failed": 1, "incomplete": 2, "blocked": 3}.get(status, 2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--diagnose", action="store_true", help="Check Gemini CLI availability and auth.")
    parser.add_argument("--backend", choices=("auto", "agy", "gemini"), default="auto", help="Backend CLI selection.")
    parser.add_argument("--output", type=Path, help="Destination .html file path for the generated standalone mockup.")
    parser.add_argument("--guidelines-file", type=Path, help="Optional Markdown file with shared UI design principles.")
    parser.add_argument("--guidelines-git", help="Optional <repo_path>:<git_ref>:<file_path> spec for UI guidelines.")
    parser.add_argument("--resume", dest="resume_id", help="Resume an existing conversation/session ID for layout tweaks.")
    parser.add_argument("--model", help="Optional model slug.")
    parser.add_argument("--effort", choices=("low", "medium", "high", "xhigh", "max"), help="Optional reasoning effort (agy).")
    parser.add_argument("--ephemeral", action="store_true", help="Discard conversation history immediately after completion.")
    parser.add_argument("--timeout", type=int, default=240, help="Timeout in seconds (30-600, default: 240).")
    args = parser.parse_args(argv)

    timeout = max(30, min(600, args.timeout))
    if args.diagnose:
        result = diagnose(min(timeout, 90), backend=args.backend, model=args.model)
    else:
        brief = sys.stdin.read(MAX_BRIEF_BYTES + 1)
        result = generate_mockup(
            brief,
            timeout,
            backend=args.backend,
            output_path=args.output,
            guidelines_file=args.guidelines_file,
            guidelines_git=args.guidelines_git,
            model=args.model,
            effort=args.effort,
            resume_id=args.resume_id,
            ephemeral=args.ephemeral,
        )
    sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
    return exit_code_for(result["status"])


if __name__ == "__main__":
    raise SystemExit(main())
