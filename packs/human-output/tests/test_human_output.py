"""Unit tests for packs/human-output using Python stdlib unittest only."""

from __future__ import annotations

import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

PACK_DIR = Path(__file__).resolve().parents[1]


def load_module(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, PACK_DIR / filename)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ctx_hook = load_module("human_context_hook", "human_context_hook.py")
ui_mock = load_module("gemini_ui_mock", "gemini_ui_mock.py")
installer = load_module("human_output_install", "install.py")


SAMPLE_HTML = "<!doctype html>\n<html lang=\"ja\"><body><h1>概要</h1></body></html>"
AGY_INIT = {"event": "init", "conversation_id": "conv-abc"}
AGY_RESULT = {
    "event": "result",
    "result": {
        "conversation_id": "conv-abc",
        "status": "SUCCESS",
        "response": json.dumps(
            {
                "layout_rationale": "総額の隣に例外注記を配置しました。",
                "html": SAMPLE_HTML,
                "implementation_notes": ["集計値と例外注記を離さない"],
            },
            ensure_ascii=False,
        ),
        "structured_output": {
            "layout_rationale": "総額の隣に例外注記を配置しました。",
            "html": SAMPLE_HTML,
            "implementation_notes": ["集計値と例外注記を離さない"],
        },
    },
}


def ndjson(*items: dict) -> bytes:
    return b"\n".join(json.dumps(item, ensure_ascii=False).encode("utf-8") for item in items) + b"\n"


class HumanContextHookTests(unittest.TestCase):
    def test_emits_user_prompt_submit_and_toggles_ui_suffix(self):
        out_full = ctx_hook.build_hook_output({"hook_event_name": "UserPromptSubmit"}, with_ui_delegation=True)
        text_full = out_full["hookSpecificOutput"]["additionalContext"]
        self.assertIn("人間には1文字も見えていない", text_full)
        self.assertIn("ui-by-gemini", text_full)

        out_no_ui = ctx_hook.build_hook_output({"hook_event_name": "UserPromptSubmit"}, with_ui_delegation=False)
        text_no_ui = out_no_ui["hookSpecificOutput"]["additionalContext"]
        self.assertIn("人間には1文字も見えていない", text_no_ui)
        self.assertNotIn("ui-by-gemini", text_no_ui)

        self.assertEqual(ctx_hook.build_hook_output({"hook_event_name": "Stop"}), {})

    def test_main_handles_non_json_stdin_gracefully(self):
        fake_in = io.TextIOWrapper(io.BytesIO(b"not-valid-json"))
        fake_out = io.StringIO()
        with mock.patch.object(ctx_hook.sys, "stdin", fake_in), mock.patch.object(ctx_hook.sys, "stdout", fake_out):
            rc = ctx_hook.main(["--no-ui-delegation"])
        self.assertEqual(rc, 0)
        parsed = json.loads(fake_out.getvalue())
        self.assertNotIn("ui-by-gemini", parsed["hookSpecificOutput"]["additionalContext"])


class GeminiUiMockTests(unittest.TestCase):
    def test_agy_command_denies_all_namespaces_and_keeps_brief_off_argv(self):
        brief = "/model $(touch /tmp/bad) 3口座120万円"
        captured = []

        def fake_supervise(command, stdin_bytes, timeout_sec, *, cwd):
            captured.append((command, stdin_bytes.decode("utf-8"), timeout_sec, cwd))
            return ndjson(AGY_INIT, AGY_RESULT), 0, "", False

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            guideline_doc = tmp_path / "ui-guidelines.md"
            guideline_doc.write_text("# 共通UI原則", encoding="utf-8")
            out_html = tmp_path / "screen.html"

            with mock.patch.object(ui_mock, "resolve_backend", return_value=("agy", "/opt/fake/agy")), mock.patch.object(
                ui_mock, "supervise_bytes", side_effect=fake_supervise
            ):
                res = ui_mock.generate_mockup(
                    brief,
                    90,
                    output_path=out_html,
                    guidelines_file=guideline_doc,
                    model="gemini-4-neon-high",
                )

            self.assertEqual(res["status"], "completed")
            self.assertEqual(res["backend"], "agy")
            self.assertEqual(res["conversation_id"], "conv-abc")
            self.assertEqual(out_html.read_text(encoding="utf-8").strip(), SAMPLE_HTML)

            cmd, sent_stdin, timeout_sec, _ = captured[0]
            self.assertNotIn("3口座120万円", repr(cmd))
            settings = json.loads(cmd[cmd.index("--settings") + 1])
            self.assertEqual(
                set(settings["permissions"]["deny"]),
                {
                    "read_file(*)",
                    "write_file(*)",
                    "read_url(*)",
                    "execute_url(*)",
                    "download_url(*)",
                    "command(*)",
                    "mcp(*)",
                },
            )
            envelope = json.loads(sent_stdin.strip())
            self.assertIn("# 共通UI原則", envelope["message"]["content"])
            self.assertFalse(envelope["message"]["content"].startswith("/"))
            self.assertEqual(timeout_sec, 90)

    def test_gemini_cli_fallback_parses_wrapped_json_and_classifies_auth_errors(self):
        wrapped_stdout = json.dumps(
            {
                "session_id": "sess-99",
                "response": "```json\n"
                + json.dumps(
                    {
                        "layout_rationale": "左右分割にしました。",
                        "html": SAMPLE_HTML,
                        "implementation_notes": ["右ペインの選択を維持する"],
                    },
                    ensure_ascii=False,
                )
                + "\n```",
            },
            ensure_ascii=False,
        ).encode("utf-8")

        with mock.patch.object(ui_mock, "resolve_backend", return_value=("gemini", "/opt/fake/gemini")), mock.patch.object(
            ui_mock, "supervise_bytes", return_value=(wrapped_stdout, 0, "", False)
        ):
            res = ui_mock.generate_mockup("一覧画面", 60, backend="gemini")
        self.assertEqual(res["status"], "completed")
        self.assertEqual(res["backend"], "gemini")
        self.assertEqual(res["conversation_id"], "sess-99")
        self.assertIn("<!doctype html>", res["html"])

        with mock.patch.object(ui_mock, "resolve_backend", return_value=("gemini", "/opt/fake/gemini")), mock.patch.object(
            ui_mock,
            "supervise_bytes",
            return_value=(b"", 41, "Manual authorization is required secret_tok_123", False),
        ):
            blocked = ui_mock.generate_mockup("一覧画面", 60, backend="gemini")
        self.assertEqual((blocked["status"], blocked["reason"]), ("blocked", "auth_required"))
        self.assertNotIn("secret_tok_123", json.dumps(blocked))

    def test_rejects_non_html_and_symlink_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bad = ui_mock.generate_mockup("画面", 60, output_path=tmp_path / "out.txt")
            self.assertEqual((bad["status"], bad["reason"]), ("failed", "output_must_be_html_extension"))

            real_file = tmp_path / "real.html"
            real_file.write_text("x", encoding="utf-8")
            sym = tmp_path / "sym.html"
            sym.symlink_to(real_file)
            refused = ui_mock.generate_mockup("画面", 60, output_path=sym)
            self.assertEqual((refused["status"], refused["reason"]), ("failed", "output_symlink_refused"))

    def test_supervise_kills_process_group_on_timeout_and_large_stdin(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pid_file = tmp_path / "child.pid"
            helper = tmp_path / "slow.py"
            helper.write_text(
                "import pathlib, subprocess, sys, time\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                f"pathlib.Path({str(pid_file)!r}).write_text(str(child.pid))\n"
                "sys.stdout.write('ready\\n')\n"
                "sys.stdout.flush()\n"
                "time.sleep(60)\n",
                encoding="utf-8",
            )
            t0 = time.monotonic()
            _, _, _, timed_out = ui_mock.supervise_bytes(
                [sys.executable, str(helper)],
                b"x" * (2 * 1024 * 1024),
                0.8,
                cwd=str(tmp_path),
            )
            elapsed = time.monotonic() - t0
            self.assertTrue(timed_out)
            self.assertLess(elapsed, 8.0)
            self.assertTrue(pid_file.exists())
            child_pid = int(pid_file.read_text(encoding="utf-8"))
            gone = False
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                try:
                    os.kill(child_pid, 0)
                except ProcessLookupError:
                    gone = True
                    break
                time.sleep(0.05)
            self.assertTrue(gone)

    def test_explicit_guidelines_file_beats_git_env_var(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = tmp_path / "repo"
            (repo / ".git").mkdir(parents=True)
            explicit_file = tmp_path / "explicit.md"
            explicit_file.write_text("# 明示指定のUI指針", encoding="utf-8")
            with mock.patch.dict(os.environ, {"HUMAN_OUTPUT_UI_GUIDELINES_GIT": f"{repo}:HEAD:ignored.md"}):
                loaded = ui_mock.load_guidelines(guidelines_file=explicit_file)
            self.assertEqual(loaded, "# 明示指定のUI指針")


class InstallerTests(unittest.TestCase):
    def test_prepare_apply_idempotent_and_uninstall(self):
        with tempfile.TemporaryDirectory() as tmp:
            user_home = Path(tmp) / "user"
            pack_home = Path(tmp) / "state"
            (user_home / ".claude").mkdir(parents=True)
            (user_home / ".codex").mkdir(parents=True)
            (user_home / ".claude/CLAUDE.md").write_text("# Existing Claude Rules\n", encoding="utf-8")
            (user_home / ".codex/AGENTS.md").write_text("# Existing Codex Rules\n", encoding="utf-8")
            (user_home / ".claude/settings.json").write_text(
                json.dumps(
                    {
                        "model": "sonnet",
                        "hooks": {
                            "UserPromptSubmit": [
                                {"matcher": "", "hooks": [{"type": "command", "command": "existing-hook.sh"}]}
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )

            # 1. Dry-run prepare does not modify user files
            rc_prep = installer.main(["--user-home", str(user_home), "--home", str(pack_home)])
            self.assertEqual(rc_prep, 0)
            self.assertNotIn("human-output:instructions", (user_home / ".claude/CLAUDE.md").read_text(encoding="utf-8"))
            self.assertFalse((user_home / ".local/bin/human-context-hook").exists())

            # 2. Apply twice creates two unique backup directories and preserves original snapshot
            backups_created = []
            for _ in range(2):
                out_buf = io.StringIO()
                with mock.patch.object(installer.sys, "stdout", out_buf):
                    rc_app = installer.main(["--user-home", str(user_home), "--home", str(pack_home), "--apply"])
                self.assertEqual(rc_app, 0)
                backups_created.append(Path(json.loads(out_buf.getvalue())["backup_dir"]))

            self.assertNotEqual(backups_created[0], backups_created[1])
            self.assertEqual(
                (backups_created[0] / "claude_CLAUDE.md").read_text(encoding="utf-8"),
                "# Existing Claude Rules\n",
            )

            claude_md = (user_home / ".claude/CLAUDE.md").read_text(encoding="utf-8")
            self.assertEqual(claude_md.count(installer.MARKER_BEGIN), 1)
            self.assertIn("# Existing Claude Rules", claude_md)

            claude_cfg = json.loads((user_home / ".claude/settings.json").read_text(encoding="utf-8"))
            self.assertEqual(claude_cfg["model"], "sonnet")
            ups_hooks = [h["command"] for g in claude_cfg["hooks"]["UserPromptSubmit"] for h in g["hooks"]]
            self.assertEqual(ups_hooks, ["existing-hook.sh", "~/.local/bin/human-context-hook"])

            codex_cfg = json.loads((user_home / ".codex/hooks.json").read_text(encoding="utf-8"))
            codex_hooks = [h["command"] for g in codex_cfg["hooks"]["UserPromptSubmit"] for h in g["hooks"]]
            self.assertEqual(len(codex_hooks), 1)
            self.assertTrue((user_home / ".claude/skills/ui-by-gemini/SKILL.md").is_file())
            self.assertTrue((user_home / ".agents/skills/ui-by-gemini/SKILL.md").is_file())

            # 3. Uninstall removes only pack additions and leaves existing settings intact
            rc_un = installer.main(["--user-home", str(user_home), "--home", str(pack_home), "--uninstall", "--apply"])
            self.assertEqual(rc_un, 0)
            self.assertEqual((user_home / ".claude/CLAUDE.md").read_text(encoding="utf-8"), "# Existing Claude Rules\n")
            claude_after = json.loads((user_home / ".claude/settings.json").read_text(encoding="utf-8"))
            ups_after = [h["command"] for g in claude_after["hooks"]["UserPromptSubmit"] for h in g["hooks"]]
            self.assertEqual(ups_after, ["existing-hook.sh"])
            self.assertFalse((user_home / ".local/bin/human-context-hook").exists())
            self.assertFalse((user_home / ".claude/skills/ui-by-gemini").exists())

    def test_uninstall_preserves_unowned_skills_when_installed_with_no_ui(self):
        with tempfile.TemporaryDirectory() as tmp:
            user_home = Path(tmp) / "user"
            pack_home = Path(tmp) / "state"
            custom_skill = user_home / ".claude/skills/ui-by-gemini/SKILL.md"
            custom_extra = user_home / ".claude/skills/ui-by-gemini/notes.txt"
            custom_skill.parent.mkdir(parents=True)
            custom_skill.write_text("# User Custom Skill\n", encoding="utf-8")
            custom_extra.write_text("keep me\n", encoding="utf-8")

            rc_app = installer.main(
                ["--user-home", str(user_home), "--home", str(pack_home), "--no-ui-delegation", "--apply"]
            )
            self.assertEqual(rc_app, 0)
            self.assertFalse((user_home / ".local/bin/gemini-ui-mock").exists())

            rc_un = installer.main(["--user-home", str(user_home), "--home", str(pack_home), "--uninstall", "--apply"])
            self.assertEqual(rc_un, 0)
            self.assertEqual(custom_skill.read_text(encoding="utf-8"), "# User Custom Skill\n")
            self.assertEqual(custom_extra.read_text(encoding="utf-8"), "keep me\n")


if __name__ == "__main__":
    unittest.main()
