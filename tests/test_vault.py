from datetime import date

import pytest

from lesson_recorder import vault


def test_sanitize_and_filename():
    assert vault.sanitize_filename('Forces: F=ma / "Newton" [2]?') == "Forces F=ma Newton 2"
    assert vault.note_filename(date(2026, 12, 3), "AP US History", "The Market Revolution") == \
        "2026-12-03 AP US History - The Market Revolution.md"
    long = vault.sanitize_filename("word " * 40, 30)
    assert len(long) <= 30 and not long.endswith(" ")
    assert vault.sanitize_filename("???") == "Lesson"


def test_save_note_unique(tmp_path):
    p1 = vault.save_note(tmp_path, "a.md", "x")
    p2 = vault.save_note(tmp_path, "a.md", "y")
    assert p1.name == "a.md" and p2.name == "a (2).md"
    assert p1.read_text(encoding="utf-8") == "x\n"
    assert not list(tmp_path.glob("*.tmp"))


def test_home_note_heading_created_above_first_section_preserving_content(fake_vault):
    home = fake_vault.class_dir("Physics") / "Physics.md"
    before = home.read_bytes().decode("utf-8")
    assert vault.add_link_to_home_note(home, "2026-12-03 Physics - Forces")
    after = home.read_bytes().decode("utf-8")
    # CRLF preserved, nothing removed, special characters intact
    assert "\r\n" in after and "\n" not in after.replace("\r\n", "")
    for line in before.split("\r\n"):
        assert line in after.split("\r\n")
    assert "\u202f" in after
    lines = after.split("\r\n")
    i = lines.index("## Lesson Notes")
    assert lines[i + 2] == "- [[2026-12-03 Physics - Forces]]"
    assert i < lines.index("## Unit 03: Forces")


def test_home_note_existing_heading_newest_first_no_duplicates(tmp_path):
    home = tmp_path / "Alg 2H.md"
    home.write_text("# Alg 2H\n\n## Lesson Notes\n\n- [[old]]\n\n## Other\n- keep me\n", encoding="utf-8")
    assert vault.add_link_to_home_note(home, "new")
    assert not vault.add_link_to_home_note(home, "new")
    text = home.read_text(encoding="utf-8")
    assert text.count("[[new]]") == 1
    assert text.index("[[new]]") < text.index("[[old]]")
    assert "- keep me" in text and "## Other" in text


def test_home_note_created_if_missing(tmp_path):
    home = tmp_path / "Homeroom" / "Homeroom.md"
    vault.add_link_to_home_note(home, "2026-12-03 Homeroom - Announcements", "Homeroom")
    text = home.read_text(encoding="utf-8")
    assert text.startswith("# Homeroom") and "## Lesson Notes" in text


def test_home_note_without_sections_appends(tmp_path):
    home = tmp_path / "X.md"
    home.write_text("# X\nintro line\n", encoding="utf-8")
    vault.add_link_to_home_note(home, "n")
    assert home.read_text(encoding="utf-8") == "# X\nintro line\n\n## Lesson Notes\n\n- [[n]]\n"


def test_find_assignment_by_posted_date(fake_vault):
    d = fake_vault.class_dir("Physics")
    assert vault.find_assignment_note(d, "Physics", date(2026, 12, 3), "Momentum") == \
        "Unit 03 Lesson 03- Newton's 2nd Law"


def test_find_assignment_by_due_date(fake_vault):
    d = fake_vault.class_dir("Physics")
    assert vault.find_assignment_note(d, "Physics", date(2026, 12, 1), "Unrelated") == \
        "Unit 03 Lesson 01- What is Force"


def test_find_assignment_by_topic_words(fake_vault):
    d = fake_vault.class_dir("Physics")
    (d / "Unit 03 Forces" / "Lab 05- Friction Forces.md").write_text("# lab\n", encoding="utf-8")
    assert vault.find_assignment_note(d, "Physics", date(2026, 9, 1), "Friction Forces") == \
        "Lab 05- Friction Forces"
    # one shared generic word is not enough to link
    assert vault.find_assignment_note(d, "Physics", date(2026, 9, 1), "Force Basics") is None


def test_find_assignment_none(fake_vault):
    d = fake_vault.class_dir("Physics")
    assert vault.find_assignment_note(d, "Physics", date(2026, 9, 1), "Photosynthesis") is None
    assert vault.find_assignment_note(d.parent / "Nope", "Nope", date(2026, 9, 1), "x") is None


def test_dec_1_does_not_match_dec_13(tmp_path):
    (tmp_path / "A.md").write_text('---\nposted: "Dec 13"\n---\n', encoding="utf-8")
    assert vault.find_assignment_note(tmp_path, "C", date(2026, 12, 1), "zzz") is None


def test_topic_notes(fake_vault):
    assert "Tests and Quizzes" in vault.list_topic_notes(fake_vault.topics_dir)


def test_obsidian_uri():
    from pathlib import Path
    uri = vault.obsidian_uri(Path(r"C:\Vault\School 2026-27\Physics\2026-12-03 Physics - F.md"))
    assert uri.startswith("obsidian://open?path=C%3A%5CVault%5CSchool%202026-27")


@pytest.mark.parametrize("text,expected", [
    ('---\na: 1\nb: "two"\n---\nbody', ({"a": "1", "b": "two"}, "body")),
    ("no frontmatter", ({}, "no frontmatter")),
])
def test_parse_frontmatter(text, expected):
    assert vault.parse_frontmatter(text) == expected
