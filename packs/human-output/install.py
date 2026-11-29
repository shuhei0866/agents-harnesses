#!/usr/bin/env python3
"""Prepare, install, or uninstall the human-output pack for Claude Code and Codex."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile
import time

sys.dont_write_bytecode = True

MARKER_BEGIN = "<!-- human-output:instructions -->"
MARKER_END = "<!-- /human-output:instructions -->"

INSTRUCTION_BODY_WITH_UI = """## 人間への出力境界とUI委譲
- ツール実行で読んだコード・設定・ログは人間には1文字も見えていない。内部ファイルや作業メモは圧縮してよいが、人間への返答・報告・相談・承認依頼では次を守る：(1)前置きを省き冒頭2〜3文で「結論（全体数値と規模）・根本原因・推奨方針」を平易に言い切る、(2)「このディレクトリ/このケース」等の未共有の指示語や設定キー・変数名・CLIフラグ・頼まれていないコマンド列・生パスリンクは出さず（識別子が不可欠な場合も「平易な説明（`設定名`）」の順で最大1〜2個）、逆に現実の数値（全体と内訳・期限・制限秒数・別候補）と「素朴に動かすと何が壊れるか／復元不能になるか」の副作用は落とさず書く、(3)相談・確認は結果の差で比較して推奨1案を示し末尾に本人が即答できる運用上の問いを1文置き、調査報告でも末尾に本筋の直し方の優先順位を2文添える、(4)表と本文で同じ数値を繰り返さず通常の報告・相談は550〜800字目安に引き締め、未確認の留保は1〜2文に畳む。
- 新規画面・レイアウト変更・情報配置の見直しでは、自分でUI構造を設計せず `ui-by-gemini` スキル（`~/.local/bin/gemini-ui-mock`）で先にGeminiへ単体HTMLモックを作らせ、自分は本番コードへの組み込みと実装に専念する（配置を変えない文言等の小修正は除く）。テスト通過優先の習慣でAPIや型定義の全キーを1対1で画面の箱に並べると管理画面化するため、本番組み込みや自力実装でも内部ID等を捨てて判断値（差額・要対応数）と鮮度・欠測注記の隣接へ非可逆圧縮する。"""

INSTRUCTION_BODY_CONTEXT_ONLY = """## 人間への出力境界
- ツール実行で読んだコード・設定・ログは人間には1文字も見えていない。内部ファイルや作業メモは圧縮してよいが、人間への返答・報告・相談・承認依頼では次を守る：(1)前置きを省き冒頭2〜3文で「結論（全体数値と規模）・根本原因・推奨方針」を平易に言い切る、(2)「このディレクトリ/このケース」等の未共有の指示語や設定キー・変数名・CLIフラグ・頼まれていないコマンド列・生パスリンクは出さず（識別子が不可欠な場合も「平易な説明（`設定名`）」の順で最大1〜2個）、逆に現実の数値（全体と内訳・期限・制限秒数・別候補）と「素朴に動かすと何が壊れるか／復元不能になるか」の副作用は落とさず書く、(3)相談・確認は結果の差で比較して推奨1案を示し末尾に本人が即答できる運用上の問いを1文置き、調査報告でも末尾に本筋の直し方の優先順位を2文添える、(4)表と本文で同じ数値を繰り返さず通常の報告・相談は550〜800字目安に引き締め、未確認の留保は1〜2文に畳む。"""

SKILL_REL_PATHS = (
    ".claude/skills/ui-by-gemini/SKILL.md",
    ".agents/skills/ui-by-gemini/SKILL.md",
    ".codex/skills/ui-by-gemini/SKILL.md",
)


def ensure_private_dir(path: Path) -> None:
    existed = path.exists()
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not existed:
        os.chmod(path, 0o700)


def make_unique_backup_dir(home: Path, prefix: str) -> Path:
    backups_root = home / "backups"
    ensure_private_dir(backups_root)
    created = Path(tempfile.mkdtemp(prefix=f"{prefix}-", dir=str(backups_root)))
    os.chmod(created, 0o700)
    return created


def atomic_write(path: Path, raw: bytes, mode: int = 0o600) -> None:
    if path.is_symlink():
        raise ValueError(f"refusing symlink destination: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def is_our_hook(handler: dict) -> bool:
    cmd = str(handler.get("command", "")).strip()
    if not cmd:
        return False
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        tokens = cmd.split()
    return any(Path(tok).name in ("human-context-hook", "human_context_hook.py") for tok in tokens)


def merge_user_prompt_hook(data: dict, command: str, *, codex: bool) -> dict:
    cloned = json.loads(json.dumps(data)) if isinstance(data, dict) else {}
    events = cloned.setdefault("hooks", {})
    groups = events.setdefault("UserPromptSubmit", [])

    handler: dict = {"type": "command", "command": command}
    if codex:
        handler["timeout"] = 5
        handler["additionalContextLimit"] = 1200

    replaced = False
    cleaned_groups = []
    for group in groups:
        hooks = group.get("hooks", [])
        new_hooks = []
        for item in hooks:
            if is_our_hook(item):
                if not replaced:
                    new_hooks.append(dict(handler))
                    replaced = True
            else:
                new_hooks.append(item)
        if new_hooks:
            updated_group = dict(group)
            updated_group["hooks"] = new_hooks
            cleaned_groups.append(updated_group)

    if not replaced:
        if not codex and cleaned_groups and cleaned_groups[0].get("matcher", "") == "":
            cleaned_groups[0]["hooks"].append(dict(handler))
        else:
            entry: dict = {"hooks": [dict(handler)]}
            if not codex:
                entry["matcher"] = ""
            cleaned_groups.append(entry)

    events["UserPromptSubmit"] = cleaned_groups
    return cloned


def remove_user_prompt_hook(data: dict) -> dict:
    cloned = json.loads(json.dumps(data)) if isinstance(data, dict) else {}
    events = cloned.get("hooks")
    if not isinstance(events, dict) or "UserPromptSubmit" not in events:
        return cloned
    cleaned_groups = []
    for group in events.get("UserPromptSubmit", []):
        kept = [item for item in group.get("hooks", []) if not is_our_hook(item)]
        if kept:
            updated_group = dict(group)
            updated_group["hooks"] = kept
            cleaned_groups.append(updated_group)
    events["UserPromptSubmit"] = cleaned_groups
    return cloned


def upsert_instruction_block(text: str, *, with_ui: bool) -> str:
    body = INSTRUCTION_BODY_WITH_UI if with_ui else INSTRUCTION_BODY_CONTEXT_ONLY
    block = f"{MARKER_BEGIN}\n{body}\n{MARKER_END}"
    if MARKER_BEGIN in text or MARKER_END in text:
        if text.count(MARKER_BEGIN) != 1 or text.count(MARKER_END) != 1:
            raise ValueError("instruction markers invalid")
        start = text.index(MARKER_BEGIN)
        end = text.index(MARKER_END) + len(MARKER_END)
        if end < start:
            raise ValueError("instruction markers inverted")
        return text[:start] + block + text[end:]
    stripped = text.rstrip()
    return (f"{stripped}\n\n{block}\n") if stripped else (f"{block}\n")


def remove_instruction_block(text: str) -> str:
    if MARKER_BEGIN not in text and MARKER_END not in text:
        return text
    if text.count(MARKER_BEGIN) != 1 or text.count(MARKER_END) != 1:
        raise ValueError("instruction markers invalid")
    start = text.index(MARKER_BEGIN)
    end = text.index(MARKER_END) + len(MARKER_END)
    if end < start:
        raise ValueError("instruction markers inverted")
    before = text[:start].rstrip()
    after = text[end:].lstrip("\n")
    if before and after:
        return f"{before}\n\n{after}"
    if before:
        return f"{before}\n"
    return after


def build_hook_launcher(python_exe: str, release_dir: Path, *, with_ui: bool) -> bytes:
    extra = [] if with_ui else ["--no-ui-delegation"]
    argv_expr = [python_exe, str(release_dir / "human_context_hook.py"), *extra]
    script = (
        f"#!{python_exe}\n"
        "import os, sys\n"
        f"os.execv({python_exe!r}, {argv_expr!r} + sys.argv[1:])\n"
    )
    return script.encode("utf-8")


def build_mock_launcher(
    python_exe: str,
    release_dir: Path,
    *,
    guidelines_git: str | None,
    guidelines_file: str | None,
) -> bytes:
    defaults: list[str] = []
    if guidelines_git:
        defaults.extend(["--guidelines-git", guidelines_git])
    elif guidelines_file:
        defaults.extend(["--guidelines-file", guidelines_file])
    script = (
        f"#!{python_exe}\n"
        "import os, sys\n"
        f"base = {[python_exe, str(release_dir / 'gemini_ui_mock.py')]!r}\n"
        f"defaults = {defaults!r}\n"
        "user_args = sys.argv[1:]\n"
        "has_custom = any(a in ('--guidelines-git', '--guidelines-file') or a.startswith('--guidelines-') for a in user_args)\n"
        "os.execv(base[0], base + ([] if has_custom else defaults) + user_args)\n"
    )
    return script.encode("utf-8")


def default_pack_home(user_home: Path) -> Path:
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (user_home / ".local/share")
    return base / "agents-harnesses/human-output"


def load_existing_profile(home: Path) -> dict:
    profile_path = home / "profile.json"
    if not profile_path.is_file():
        return {}
    try:
        parsed = json.loads(profile_path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except (OSError, ValueError):
        return {}


def is_pack_created_file(path: Path, pack_skill_bytes: bytes) -> bool:
    if not path.is_file() or path.is_symlink():
        return False
    try:
        raw = path.read_bytes()
    except OSError:
        return False
    if path.name in ("human-context-hook", "gemini-ui-mock"):
        text = raw.decode("utf-8", errors="ignore")
        return "human_context_hook.py" in text or "gemini_ui_mock.py" in text
    if path.name == "SKILL.md":
        return raw == pack_skill_bytes
    return False


def resolve_owned_removals(home: Path, user_home: Path, pack_skill_bytes: bytes) -> list[Path]:
    prev = load_existing_profile(home)
    recorded = prev.get("owned_paths")
    if isinstance(recorded, list):
        return [Path(p) for p in recorded if isinstance(p, str)]
    candidates = [
        user_home / ".local/bin/human-context-hook",
        user_home / ".local/bin/gemini-ui-mock",
        *[user_home / rel for rel in SKILL_REL_PATHS],
    ]
    if prev:
        if not prev.get("with_ui_delegation", True):
            candidates = [user_home / ".local/bin/human-context-hook"]
        return [p for p in candidates if is_pack_created_file(p, pack_skill_bytes)]
    return [p for p in candidates if is_pack_created_file(p, pack_skill_bytes)]


def remove_owned_files(paths: list[Path], user_home: Path) -> None:
    skill_dirs = {user_home / Path(rel).parent for rel in SKILL_REL_PATHS}
    for item in paths:
        if item.is_symlink() or item.is_file():
            item.unlink(missing_ok=True)
    for skill_dir in skill_dirs:
        if skill_dir.is_dir() and not skill_dir.is_symlink():
            try:
                skill_dir.rmdir()
            except OSError:
                pass


def run_uninstall(home: Path, user_home: Path, pack_skill_bytes: bytes, *, apply: bool) -> int:
    targets = [
        user_home / ".codex/hooks.json",
        user_home / ".claude/settings.json",
        user_home / ".codex/AGENTS.md",
        user_home / ".claude/CLAUDE.md",
    ]
    removals = resolve_owned_removals(home, user_home, pack_skill_bytes)
    profile_path = home / "profile.json"

    if not apply:
        print(
            json.dumps(
                {
                    "status": "uninstall_prepared",
                    "modify": [str(p) for p in targets if p.exists()],
                    "remove": [str(p) for p in removals if p.exists()],
                },
                ensure_ascii=False,
            )
        )
        return 0

    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_dir = make_unique_backup_dir(home, f"uninstall-{stamp}")

    for path in targets:
        if not path.exists():
            continue
        if path.is_symlink():
            raise ValueError(f"refusing symlink config: {path}")
        raw = path.read_bytes()
        safe_name = str(path.relative_to(user_home)).lstrip(".").replace("/", "_")
        atomic_write(backup_dir / safe_name, raw, 0o600)
        if path.suffix == ".json":
            updated = remove_user_prompt_hook(json.loads(raw.decode("utf-8")))
            atomic_write(path, (json.dumps(updated, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), path.stat().st_mode & 0o777)
        else:
            updated_text = remove_instruction_block(raw.decode("utf-8"))
            atomic_write(path, updated_text.encode("utf-8"), path.stat().st_mode & 0o777)

    remove_owned_files(removals, user_home)
    if profile_path.is_file() and not profile_path.is_symlink():
        profile_path.unlink(missing_ok=True)

    print(json.dumps({"status": "uninstalled", "backup_dir": str(backup_dir)}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user-home", type=Path, default=Path.home())
    parser.add_argument("--home", type=Path, help="Pack state/release directory.")
    parser.add_argument("--guidelines-git", help="Optional <repo_path>:<git_ref>:<file_path> for UI guidelines.")
    parser.add_argument("--guidelines-file", type=Path, help="Optional Markdown file path for UI guidelines.")
    parser.add_argument("--no-ui-delegation", action="store_true", help="Install only the Japanese context-boundary hook/instructions.")
    parser.add_argument("--apply", action="store_true", help="Write changes to user configuration files.")
    parser.add_argument("--uninstall", action="store_true", help="Remove installed hooks, markers, launchers, and skill copies.")
    args = parser.parse_args(argv)

    user_home = args.user_home.expanduser().resolve()
    home = (args.home.expanduser().resolve() if args.home else default_pack_home(user_home))
    source = Path(__file__).resolve().parent
    source_files = {
        "human_context_hook.py": (source / "human_context_hook.py").read_bytes(),
        "gemini_ui_mock.py": (source / "gemini_ui_mock.py").read_bytes(),
        "skills/ui-by-gemini/SKILL.md": (source / "skills/ui-by-gemini/SKILL.md").read_bytes(),
    }

    if args.uninstall:
        return run_uninstall(home, user_home, source_files["skills/ui-by-gemini/SKILL.md"], apply=args.apply)

    with_ui = not args.no_ui_delegation
    version = hashlib.sha256(b"".join(source_files.values())).hexdigest()[:16]
    release_dir = home / "releases" / version

    prev_profile = load_existing_profile(home)
    prev_owned = set(prev_profile.get("owned_paths", [])) if isinstance(prev_profile.get("owned_paths"), list) else set()

    hook_bin_path = user_home / ".local/bin/human-context-hook"
    mock_bin_path = user_home / ".local/bin/gemini-ui-mock"
    managed_candidates = [hook_bin_path]
    if with_ui:
        managed_candidates.append(mock_bin_path)
        managed_candidates.extend(user_home / rel for rel in SKILL_REL_PATHS)

    owned_paths: list[str] = []
    for cand in managed_candidates:
        cand_str = str(cand)
        if not cand.exists() or cand_str in prev_owned or is_pack_created_file(cand, source_files["skills/ui-by-gemini/SKILL.md"]):
            owned_paths.append(cand_str)

    stale_owned_ui = [
        Path(p)
        for p in prev_owned
        if not with_ui and Path(p) != hook_bin_path
    ]

    guidelines_file_str = str(args.guidelines_file.expanduser().resolve()) if args.guidelines_file else None
    profile = {
        "schema_version": 2,
        "source_release": version,
        "with_ui_delegation": with_ui,
        "guidelines_git": args.guidelines_git,
        "guidelines_file": guidelines_file_str,
        "owned_paths": owned_paths,
    }

    destinations: dict[Path, tuple[bytes, int]] = {
        home / "profile.json": ((json.dumps(profile, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), 0o600),
        hook_bin_path: (build_hook_launcher(sys.executable, release_dir, with_ui=with_ui), 0o755),
    }
    if with_ui:
        destinations[mock_bin_path] = (
            build_mock_launcher(
                sys.executable,
                release_dir,
                guidelines_git=args.guidelines_git,
                guidelines_file=guidelines_file_str,
            ),
            0o755,
        )
        for rel in SKILL_REL_PATHS:
            dst_skill = user_home / rel
            if str(dst_skill) in owned_paths:
                destinations[dst_skill] = (source_files["skills/ui-by-gemini/SKILL.md"], 0o644)

    for codex, rel in ((True, ".codex/hooks.json"), (False, ".claude/settings.json")):
        cfg_path = user_home / rel
        if cfg_path.is_symlink():
            raise ValueError(f"hook config is symlink: {cfg_path}")
        existing = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
        cmd_str = shlex.quote(str(hook_bin_path)) if codex else "~/.local/bin/human-context-hook"
        merged = merge_user_prompt_hook(existing, cmd_str, codex=codex)
        mode = (cfg_path.stat().st_mode & 0o777) if cfg_path.exists() else 0o600
        destinations[cfg_path] = ((json.dumps(merged, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), mode)

    for rel in (".codex/AGENTS.md", ".claude/CLAUDE.md"):
        doc_path = user_home / rel
        if doc_path.is_symlink():
            raise ValueError(f"instruction file is symlink: {doc_path}")
        existing_text = doc_path.read_text(encoding="utf-8") if doc_path.exists() else ""
        updated_text = upsert_instruction_block(existing_text, with_ui=with_ui)
        mode = (doc_path.stat().st_mode & 0o777) if doc_path.exists() else 0o644
        destinations[doc_path] = (updated_text.encode("utf-8"), mode)

    for dst_path in destinations:
        if dst_path.is_symlink():
            raise ValueError(f"destination symlink refused: {dst_path}")

    ensure_private_dir(home)
    prepared_dir = home / "prepared" / version
    ensure_private_dir(prepared_dir)
    plan = {
        "version": version,
        "applied": False,
        "codex_hook_trust_required": True,
        "destinations": [str(p) for p in destinations],
        "remove_stale_owned": [str(p) for p in stale_owned_ui],
        "profile": profile,
    }
    atomic_write(prepared_dir / "plan.json", (json.dumps(plan, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), 0o600)

    if not args.apply:
        print(json.dumps({"status": "prepared", "version": version, "plan": str(prepared_dir / "plan.json")}, ensure_ascii=False))
        return 0

    for rel_name, raw_bytes in source_files.items():
        rel_target = release_dir / rel_name
        if rel_target.exists() and rel_target.read_bytes() != raw_bytes:
            raise ValueError(f"immutable release mismatch: {rel_target}")
        mode = 0o755 if rel_name.endswith(".py") else 0o644
        atomic_write(rel_target, raw_bytes, mode)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_dir = make_unique_backup_dir(home, f"{stamp}-{version[:8]}")
    for rel in (".codex/hooks.json", ".claude/settings.json", ".codex/AGENTS.md", ".claude/CLAUDE.md"):
        src_cfg = user_home / rel
        if src_cfg.exists():
            safe_name = rel.lstrip(".").replace("/", "_")
            atomic_write(backup_dir / safe_name, src_cfg.read_bytes(), 0o600)

    for dst_path, (raw_bytes, mode) in destinations.items():
        atomic_write(dst_path, raw_bytes, mode)

    if stale_owned_ui:
        remove_owned_files(stale_owned_ui, user_home)

    plan["applied"] = True
    plan["backup_dir"] = str(backup_dir)
    atomic_write(prepared_dir / "plan.json", (json.dumps(plan, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), 0o600)
    print(json.dumps({"status": "installed", "version": version, "backup_dir": str(backup_dir)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
