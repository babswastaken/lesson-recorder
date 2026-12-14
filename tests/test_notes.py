import re

from conftest import FAKE_CLAUDE_NOTE, FAKE_TRANSCRIPT, FakeClient

from lesson_recorder import notes
from lesson_recorder.pipeline import build_and_save
from lesson_recorder.vault import parse_frontmatter

TOPICS = ["DBQ", "Extemp", "Labs", "Readings", "Tests and Quizzes", "Writing"]


def finalize(md=FAKE_CLAUDE_NOTE, assignment=None, today=None):
    from datetime import date
    return notes.finalize_note(md, "Physics", today or date(2026, 12, 3), FAKE_TRANSCRIPT, TOPICS, assignment)


def test_frontmatter_fields():
    out = finalize()
    fm, body = parse_frontmatter(out)
    assert fm["date"] == "2026-12-03"
    assert fm["class"] == "Physics"
    assert fm["topic"] == "Newton's Second Law"
    assert "lesson-notes" in fm["tags"] and "physics" in fm["tags"]
    assert out.startswith("---\n")


def test_class_line_first_and_only_real_topic_links():
    out = finalize(assignment="Unit 03 Lesson 03- Newton's 2nd Law")
    _, body = parse_frontmatter(out)
    first = body.split("\n", 1)[0]
    assert first.startswith("Class: [[Physics]]")
    assert "[[Tests and Quizzes]]" in first
    assert "Not A Real Topic" not in out
    assert first.endswith("Assignment: [[Unit 03 Lesson 03- Newton's 2nd Law]]")


def test_class_line_added_when_model_omits_it():
    md = "---\ntopic: \"Forces\"\n---\n# Forces\n\n## Summary\nStuff."
    _, body = parse_frontmatter(finalize(md))
    assert body.startswith("Class: [[Physics]]\n")


def test_raw_transcript_callout_is_last_and_unique():
    out = finalize()
    assert out.count("> [!quote]- Raw transcript") == 1
    assert "model-copied transcript" not in out
    tail = out[out.index("> [!quote]- Raw transcript"):]
    assert all(l.startswith(">") for l in tail.strip().split("\n"))
    assert "newtons second law" in tail
    assert out.endswith("\n")


def test_required_sections_survive():
    out = finalize()
    for h in ("## Summary", "## Key Terms", "## Worked Examples", "## Homework and Due Dates",
              "## Questions to Review", "> [!example]-", "> > [!success]- Answer", "$$"):
        assert h in out


def test_mermaid_unquoted_parentheses_get_quoted():
    out = finalize()
    code = notes.mermaid_blocks(out)[0]
    assert 'A["Net force (N)"]' in code
    assert 'B["Acceleration"]' in code
    assert notes.mermaid_problems(out) == []


def test_mermaid_problem_detection():
    bad = "```mermaid\nflowchart TD\n    A[\"x\"] --> B[\"y\"\n```\n```mermaid\nflowchat TD\n A-->B\n```"
    probs = notes.mermaid_problems(bad)
    assert any("unbalanced" in p for p in probs)
    assert any("unknown diagram type" in p for p in probs)
    good = ("```mermaid\ntimeline\n    title Early Republic\n    1787 : Constitutional Convention\n"
            "    1791 : Bill of Rights\n```\n```mermaid\nmindmap\n  root((Faith))\n    Grace\n    Sacraments\n```")
    assert notes.mermaid_problems(good) == []


def test_mindmap_fix_strips_shape_chars():
    md = "```mermaid\nmindmap\n  root((Theme))\n    Courage (moral): Atticus\n\n    Justice\n```"
    fixed = notes.fix_mermaid(md)
    code = notes.mermaid_blocks(fixed)[0]
    assert "Courage moral Atticus" in code
    assert "\n\n" not in code


def test_generate_calls_claude_with_transcript_and_topics():
    from datetime import date
    client = FakeClient(FAKE_CLAUDE_NOTE)
    req = notes.NoteRequest("Physics", date(2026, 12, 3), FAKE_TRANSCRIPT, TOPICS)
    md = notes.generate_note_markdown(req, "claude-opus-5-5", "medium", client)
    assert "Newton's Second Law" in md
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["output_config"] == {"effort": "medium"}
    assert call["fallbacks"] == "default"
    user = call["messages"][0]["content"]
    assert "Tests and Quizzes" in user and "newtons second law" in user


def test_generate_repairs_broken_mermaid():
    from datetime import date
    broken = FAKE_CLAUDE_NOTE.replace('flowchart LR', 'flowchrt LR')
    fixed_reply = '```mermaid\nflowchart LR\n    A["Net force"] --> B["Acceleration"]\n```'
    client = FakeClient(broken, fixed_reply)
    req = notes.NoteRequest("Physics", date(2026, 12, 3), FAKE_TRANSCRIPT, TOPICS)
    md = notes.generate_note_markdown(req, "claude-opus-5-5", "medium", client)
    assert len(client.calls) == 2
    assert "flowchrt" not in md
    assert notes.mermaid_problems(md) == []


def test_prompt_separates_speech_types():
    p = notes.SYSTEM_PROMPT
    for phrase in ("Student questions", "## Class Q&A", "Classwork discussion", "## Class Activities",
                   "Off-topic student chatter", "cut it entirely"):
        assert phrase in p


def test_class_qa_section_survives_finalize():
    md = FAKE_CLAUDE_NOTE.replace("## Homework and Due Dates",
                                  "## Class Q&A\n- **Q:** Is mass the same as weight? **A:** No.\n\n"
                                  "## Homework and Due Dates")
    assert "## Class Q&A" in finalize(md)


def test_strip_outer_fence():
    assert notes.strip_outer_fence("```markdown\n# Hi\n```") == "# Hi"


def test_transcript_only_note():
    from datetime import date
    out = notes.transcript_only_note("Physics", date(2026, 12, 3), FAKE_TRANSCRIPT)
    assert "Class: [[Physics]]" in out and "> [!quote]- Raw transcript" in out


def test_pipeline_end_to_end_with_fake_claude(fake_vault, today):
    client = FakeClient(FAKE_CLAUDE_NOTE)
    res = build_and_save(fake_vault, "Physics", FAKE_TRANSCRIPT, today, client=client)
    assert res.path.name == "2026-12-03 Physics - Newton's Second Law.md"
    assert res.path.parent == fake_vault.class_dir("Physics")
    assert res.assignment == "Unit 03 Lesson 03- Newton's 2nd Law"
    content = res.path.read_text(encoding="utf-8")
    assert "Assignment: [[Unit 03 Lesson 03- Newton's 2nd Law]]" in content
    home = res.home_note.read_text(encoding="utf-8")
    assert "## Lesson Notes" in home and f"[[{res.path.stem}]]" in home
    assert res.uri.startswith("obsidian://open?path=")
    # second run on the same day gets a unique filename
    res2 = build_and_save(fake_vault, "Physics", FAKE_TRANSCRIPT, today, client=FakeClient(FAKE_CLAUDE_NOTE))
    assert res2.path.name.endswith("(2).md")


def test_pipeline_sends_labeled_text_but_keeps_raw_whisper_text(fake_vault, today):
    client = FakeClient(FAKE_CLAUDE_NOTE)
    labeled = "[teacher] Newton's second law: F = ma.\n[chatter] Did you see the game?"
    raw = "newtons second law f equals m a did you see the game"
    res = build_and_save(fake_vault, "Physics", labeled, today, client=client, raw_transcript=raw,
                         vocabulary=["Newton's Laws", "inertia"])
    user = client.calls[0]["messages"][0]["content"]
    assert "[chatter] Did you see the game?" in user
    assert "labeled during class" in user
    assert "Class vocabulary (use these spellings): Newton's Laws; inertia" in user
    tail = res.path.read_text(encoding="utf-8").split("> [!quote]- Raw transcript", 1)[1]
    assert raw in tail and "[chatter]" not in tail


def test_pipeline_rejects_empty_transcript(fake_vault, today):
    import pytest
    with pytest.raises(notes.NoteGenerationError):
        build_and_save(fake_vault, "Physics", "   ", today, client=FakeClient())


def test_note_has_no_html_or_broken_callouts():
    out = finalize()
    # every callout opener is a valid Obsidian callout type
    for m in re.finditer(r"^> (?:> )?\[!(\w+)\]", out, re.M):
        assert m.group(1) in {"example", "success", "question", "quote", "warning", "note"}
