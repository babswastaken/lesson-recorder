"""New-class creation, auto-detecting the class, and the Homelife default."""
import pytest

from conftest import FAKE_CLAUDE_NOTE, FAKE_TRANSCRIPT, FakeClient

from lesson_recorder import notes, vault
from lesson_recorder.config import AUTO_CLASS, DEFAULT_CLASSES, Settings
from lesson_recorder.pipeline import build_and_save

INDEX = ("# School 2026-27\n\nIntro.\n\n## Classes and clubs\n\n- [[AI Club]]\n- [[Homeroom]]\n"
         "- [[School 2026-27/Physics/Physics]]\n- [[Weight Room PE]]\n\n## Topics\n\n- [[Labs]]\n")


@pytest.fixture
def school(fake_vault, monkeypatch):
    monkeypatch.setattr(Settings, "save", lambda self, *a, **k: None)  # never touch real settings
    idx = fake_vault.school_dir / "School 2026-27.md"
    idx.write_text(INDEX, encoding="utf-8")
    return fake_vault


def test_ensure_class_creates_folder_home_and_index_link(school):
    made = vault.ensure_class(school.school_dir, "Homelife")
    assert made == {"folder": True, "home": True, "index": True}
    home = school.school_dir / "Homelife" / "Homelife.md"
    assert home.read_text(encoding="utf-8") == "# Homelife\n\nBack to [[School 2026-27]]\n"
    idx = (school.school_dir / "School 2026-27.md").read_text(encoding="utf-8")
    lines = idx.split("\n")
    assert lines.index("- [[Homelife]]") == lines.index("- [[Weight Room PE]]") + 1  # end of the list
    assert idx.index("[[Homelife]]") < idx.index("## Topics")
    for old in INDEX.split("\n"):               # nothing removed (Weight Room PE stays)
        assert old in lines


def test_ensure_class_is_idempotent_and_respects_path_links(school):
    vault.ensure_class(school.school_dir, "Homelife")
    before = (school.school_dir / "School 2026-27.md").read_text(encoding="utf-8")
    assert vault.ensure_class(school.school_dir, "Homelife") == {"folder": False, "home": False, "index": False}
    # Physics is linked as [[School 2026-27/Physics/Physics]] and already has a home note
    assert vault.ensure_class(school.school_dir, "Physics") == {"folder": False, "home": False, "index": False}
    assert (school.school_dir / "School 2026-27.md").read_text(encoding="utf-8") == before


def test_ensure_class_keeps_existing_home_note(school):
    d = school.school_dir / "Chemistry"
    d.mkdir()
    (d / "Chemistry.md").write_text("# Chemistry\nmine\n", encoding="utf-8")
    made = vault.ensure_class(school.school_dir, "Chemistry")
    assert made["home"] is False and (d / "Chemistry.md").read_text(encoding="utf-8") == "# Chemistry\nmine\n"


def test_ensure_class_without_index_note(fake_vault):
    vault.ensure_class(fake_vault.school_dir, "Chemistry")
    assert (fake_vault.school_dir / "Chemistry" / "Chemistry.md").exists()
    assert not (fake_vault.school_dir / "School 2026-27.md").exists()


def test_clean_class_name():
    assert vault.clean_class_name("  Driver's Ed: Part 1 ") == "Driver's Ed Part 1"
    assert vault.clean_class_name("   ") == ""


@pytest.mark.parametrize("md,expected", [
    ('---\nclass: "physics"\n---\nClass: [[Physics]]\n', ("Physics", False)),
    ('---\nclass: ""\n---\nClass: [[Alg 2H]] · [[Labs]]\n', ("Alg 2H", False)),
    ('---\nclass: "AP US history"\n---\n', ("AP US History", False)),
    ('---\nclass: "Chemistry"\n---\nClass: [[Chemistry]]\n', ("Chemistry", True)),
    ("# no class anywhere\n", ("Unsorted", True)),
])
def test_detect_class(md, expected):
    assert notes.detect_class(md, ["Physics", "Alg 2H", "AP US History"]) == expected


def test_auto_detect_saves_into_the_right_existing_class(school, today):
    client = FakeClient(FAKE_CLAUDE_NOTE)   # model answers class: "Physics"
    res = build_and_save(school, AUTO_CLASS, FAKE_TRANSCRIPT, today, client=client)
    assert res.class_name == "Physics" and not res.new_class
    assert res.path.parent == school.class_dir("Physics")
    user = client.calls[0]["messages"][0]["content"]
    assert "Class: UNKNOWN" in user and "Physics" in user and "Homeroom" in user
    assert "Class: [[Physics]]" in res.path.read_text(encoding="utf-8")


def test_auto_detect_creates_a_new_class_when_nothing_fits(school, today):
    chem = FAKE_CLAUDE_NOTE.replace('class: "Physics"', 'class: "Chemistry"').replace(
        "Class: [[Physics]]", "Class: [[Chemistry]]")
    res = build_and_save(school, AUTO_CLASS, FAKE_TRANSCRIPT, today, client=FakeClient(chem))
    assert res.class_name == "Chemistry" and res.new_class
    assert "Chemistry" in school.classes
    assert res.path.parent == school.school_dir / "Chemistry"
    assert "[[Chemistry]]" in (school.school_dir / "School 2026-27.md").read_text(encoding="utf-8")
    home = (school.school_dir / "Chemistry" / "Chemistry.md").read_text(encoding="utf-8")
    assert "Back to [[School 2026-27]]" in home and f"[[{res.path.stem}]]" in home


def test_saving_to_a_class_without_a_folder_sets_it_up(school, today):
    res = build_and_save(school, "Homelife", FAKE_TRANSCRIPT, today, client=FakeClient(FAKE_CLAUDE_NOTE))
    assert res.path.parent == school.school_dir / "Homelife"
    home = (school.school_dir / "Homelife" / "Homelife.md").read_text(encoding="utf-8")
    assert home.startswith("# Homelife\n\nBack to [[School 2026-27]]")


def test_defaults_are_generic():
    assert "Homeroom" in DEFAULT_CLASSES and Settings().vault_path == ""
    assert Settings().whisper_for(AUTO_CLASS) == ("base.en", "en")
