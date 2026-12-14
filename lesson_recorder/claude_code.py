"""Write notes through your Claude subscription by running Claude Code headless.

`claude -p` uses the account you signed in with (`claude auth login`), so it
counts toward your Pro/Max plan's usage limits instead of costing API credit.
Tools, MCP servers and project settings are all switched off: Claude only reads
the prompt and returns text.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .config import APP_DIR

CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class ClaudeCodeError(RuntimeError):
    pass


def find_cli() -> str | None:
    found = shutil.which("claude")
    if found:
        return found
    for p in (Path.home() / ".local" / "bin" / "claude.exe", Path.home() / ".local" / "bin" / "claude"):
        if p.exists():
            return str(p)
    return None


def _env() -> dict:
    env = dict(os.environ)
    # An API key in the environment would be used instead of the subscription.
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(k, None)
    return env


def auth_status(timeout: float = 30) -> dict:
    """{'loggedIn': bool, ...} or {'loggedIn': False, 'error': ...}."""
    exe = find_cli()
    if not exe:
        return {"loggedIn": False, "error": "Claude Code is not installed"}
    try:
        out = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, timeout=timeout,
                             env=_env(), creationflags=CREATE_NO_WINDOW, encoding="utf-8")
        return json.loads(out.stdout)
    except Exception as e:  # noqa: BLE001
        return {"loggedIn": False, "error": str(e)}


def open_login_window() -> bool:
    """Opens a console window running `claude auth login` (browser sign-in)."""
    exe = find_cli()
    if not exe:
        return False
    flags = subprocess.CREATE_NEW_CONSOLE if sys.platform == "win32" else 0
    subprocess.Popen([exe, "auth", "login"], env=_env(), creationflags=flags)
    return True


def build_command(exe: str, model: str, effort: str, system_file: str) -> list[str]:
    cmd = [exe, "-p", "--output-format", "json",
           "--system-prompt-file", system_file,
           "--tools", "",                  # no file/shell/web tools: text in, text out
           "--strict-mcp-config",          # no MCP servers
           "--setting-sources", "",        # ignore user/project settings, hooks, CLAUDE.md
           "--no-session-persistence"]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--effort", effort]
    return cmd


def run(system: str, user: str, model: str = "", effort: str = "", timeout: float = 900,
        runner=subprocess.run) -> str:
    exe = find_cli()
    if not exe:
        raise ClaudeCodeError("Claude Code isn't installed. Open Settings > Notes > Sign in.")
    work = APP_DIR / "claude-work"        # empty folder: no project files or CLAUDE.md in reach
    work.mkdir(parents=True, exist_ok=True)
    fd, sys_path = tempfile.mkstemp(prefix="system-", suffix=".txt", dir=work)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(system)
        try:
            out = runner(build_command(exe, model, effort, sys_path), input=user, capture_output=True,
                         text=True, encoding="utf-8", timeout=timeout, cwd=str(work), env=_env(),
                         creationflags=CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired as e:
            raise ClaudeCodeError("Claude took too long to answer (timed out).") from e
    finally:
        Path(sys_path).unlink(missing_ok=True)
    return parse_result(out.stdout, out.stderr, out.returncode)


def parse_result(stdout: str, stderr: str = "", returncode: int = 0) -> str:
    data = None
    for line in reversed((stdout or "").strip().splitlines()):
        try:
            data = json.loads(line)
            break
        except ValueError:
            continue
    if not isinstance(data, dict):
        msg = (stderr or stdout or "no output").strip().splitlines()
        raise ClaudeCodeError(f"Claude Code failed: {msg[-1] if msg else 'no output'}")
    text = str(data.get("result") or "")
    if data.get("is_error") or data.get("subtype") not in (None, "success"):
        low = text.lower()
        if "login" in low or "log in" in low or "auth" in low:
            raise ClaudeCodeError("Not signed in to Claude. Open Settings > Notes > Sign in.")
        if "limit" in low:
            raise ClaudeCodeError(f"Your Claude plan's usage limit was reached: {text}")
        raise ClaudeCodeError(f"Claude Code error: {text or data.get('subtype')}")
    if not text.strip():
        raise ClaudeCodeError("Claude returned an empty answer.")
    return text
