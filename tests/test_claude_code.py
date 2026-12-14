"""Notes through the Claude subscription (Claude Code headless)."""
import json
from datetime import date
from types import SimpleNamespace

import pytest

from lesson_recorder import claude_code, notes
from lesson_recorder.config import Settings
from lesson_recorder.session import LessonSession


def ok(text):
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": text})


def test_command_has_no_tools_settings_or_mcp():
    cmd = claude_code.build_command("claude.exe", "claude-opus-5-5", "medium", "sys.txt")
    assert cmd[:2] == ["claude.exe", "-p"]
    assert cmd[cmd.index("--tools") + 1] == ""
    assert cmd[cmd.index("--setting-sources") + 1] == ""
    assert "--strict-mcp-config" in cmd and "--no-session-persistence" in cmd
    assert cmd[cmd.index("--model") + 1] == "claude-opus-5-5"
    assert cmd[cmd.index("--system-prompt-file") + 1] == "sys.txt"
    assert cmd[cmd.index("--output-format") + 1] == "json"


def test_parse_success_ignores_noise_lines():
    assert claude_code.parse_result("warming up\n" + ok("# Note")) == "# Note"


@pytest.mark.parametrize("payload,needle", [
    ({"is_error": True, "result": "Not logged in · Please run /login"}, "Not signed in"),
    ({"is_error": True, "result": "Claude usage limit reached. Resets 5pm"}, "usage limit"),
    ({"is_error": True, "subtype": "error_during_execution", "result": "boom"}, "boom"),
])
def test_parse_errors_are_readable(payload, needle):
    with pytest.raises(claude_code.ClaudeCodeError, match=needle):
        claude_code.parse_result(json.dumps(payload))


def test_parse_garbage():
    with pytest.raises(claude_code.ClaudeCodeError):
        claude_code.parse_result("", "some crash text", 1)


def test_run_passes_prompt_on_stdin_without_api_key(monkeypatch, tmp_path):
    monkeypatch.setattr(claude_code, "find_cli", lambda: "claude.exe")
    monkeypatch.setattr(claude_code, "APP_DIR", tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-be-passed")
    seen = {}

    def runner(cmd, **kw):
        seen.update(kw, cmd=cmd)
        sys_file = cmd[cmd.index("--system-prompt-file") + 1]
        seen["system"] = open(sys_file, encoding="utf-8").read()
        return SimpleNamespace(stdout=ok("note text"), stderr="", returncode=0)

    assert claude_code.run("SYSTEM", "TRANSCRIPT", "claude-opus-5-5", "medium", runner=runner) == "note text"
    assert seen["input"] == "TRANSCRIPT" and seen["system"] == "SYSTEM"
    assert "ANTHROPIC_API_KEY" not in seen["env"]
    assert seen["cwd"] == str(tmp_path / "claude-work")
    assert not list((tmp_path / "claude-work").glob("system-*"))  # temp prompt file removed


def test_run_without_cli(monkeypatch):
    monkeypatch.setattr(claude_code, "find_cli", lambda: None)
    with pytest.raises(claude_code.ClaudeCodeError, match="isn't installed"):
        claude_code.run("s", "u")


def test_notes_route_through_subscription(monkeypatch):
    calls = []

    def fake_run(system, user, model, effort):
        calls.append((model, effort, "<transcript>" in user))
        return "---\ntopic: \"Forces\"\n---\nClass: [[Physics]]\n\n# Forces\n"

    monkeypatch.setattr(claude_code, "run", fake_run)
    req = notes.NoteRequest("Physics", date(2026, 12, 4), "f equals m a", [])
    md = notes.generate_note_markdown(req, "claude-opus-5-5", "medium", backend="subscription")
    assert "# Forces" in md and calls == [("claude-opus-5-5", "medium", True)]


def test_subscription_errors_become_note_errors(monkeypatch):
    def fail(*a):
        raise claude_code.ClaudeCodeError("Not signed in to Claude.")
    monkeypatch.setattr(claude_code, "run", fail)
    with pytest.raises(notes.NoteGenerationError, match="Not signed in"):
        notes.call_claude("s", "u", "m", backend="subscription")


def test_live_fixing_off_on_subscription(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    s = Settings(notes_backend="subscription", live_corrections=True)
    assert LessonSession(s, "Physics").corrector is None
    s.notes_backend = "api"
    assert LessonSession(s, "Physics").corrector is not None


def test_default_backend_is_subscription():
    assert Settings().notes_backend == "subscription"
