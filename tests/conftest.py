import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lesson_recorder.config import Settings  # noqa: E402

FAKE_TRANSCRIPT = """\
okay everybody um sit down so today we're doing newtons second law, the net force on an object \
equals mass times acceleration so f equals m a. uh remember from yesterday force is measured in \
newtons which is a kilogram meter per second squared.

so example one a two kilogram cart is pushed with a net force of ten newtons what's the \
acceleration, you just do ten divided by two you get five meters per second squared. like that.

okay homework is lesson two a in the physics classroom due friday and remember the unit three \
quiz is next wednesday so study the free body diagrams."""

FAKE_CLAUDE_NOTE = """\
---
date: 2026-12-03
class: "Physics"
topic: "Newton's Second Law"
tags: [lesson-notes, physics, newtons-laws, forces]
---
Class: [[Physics]] · [[Tests and Quizzes]] · [[Not A Real Topic]]

# Newton's Second Law

## Summary
The net force on an object equals its mass times its acceleration.

## Newton's Second Law
- **Net force** causes acceleration: $F_{net} = ma$
- Force is measured in newtons: $1\\,\\text{N} = 1\\,\\text{kg}\\cdot\\text{m/s}^2$

$$a = \\frac{F_{net}}{m}$$

```mermaid
flowchart LR
    A[Net force (N)] --> B["Acceleration"]
    C[Mass] --> B
```

## Key Terms
- **Net force**: the vector sum of all forces on an object

## Worked Examples
A 2 kg cart with 10 N net force: $a = 10/2 = 5\\,\\text{m/s}^2$.

### Practice Problems
> [!example]- Practice 1: Heavier cart
> A 4 kg cart is pushed with 12 N. Find $a$.
>
> > [!success]- Answer
> > $a = 12/4 = $ **3 m/s²**

## Homework and Due Dates
- Physics Classroom Lesson 2a, due Friday
- Unit 3 quiz next Wednesday

## Questions to Review
> [!question]- What is Newton's second law?
> $F_{net} = ma$

> [!quote]- Raw transcript
> model-copied transcript that should be replaced
"""


class FakeStream:
    def __init__(self, text, stop_reason="end_turn"):
        self.msg = SimpleNamespace(stop_reason=stop_reason,
                                   content=[SimpleNamespace(type="thinking", thinking=""),
                                            SimpleNamespace(type="text", text=text)])

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.msg


class FakeClient:
    """Mimics anthropic.Anthropic().beta.messages.stream(...)."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs):
        self.calls.append(kwargs)
        return FakeStream(self.responses.pop(0))


@pytest.fixture
def fake_vault(tmp_path):
    school = tmp_path / "Life" / "School 2026-27"
    (school / "Topics").mkdir(parents=True)
    for t in ("Writing", "Tests and Quizzes", "Readings", "Extemp", "DBQ", "Labs"):
        (school / "Topics" / f"{t}.md").write_text(f"# {t}\n", encoding="utf-8")
    phys = school / "Physics"
    (phys / "Unit 03 Forces").mkdir(parents=True)
    (phys / "Physics.md").write_bytes(
        "# Physics\r\n\r\nBack to [[School 2026-27]]\r\n\r\n## Unit 03: Forces\r\n\r\n"
        "- [[Unit 03 Lesson 01- What is Force]] (Due Dec 1, 8:05 AM)\r\n".encode("utf-8"))
    (phys / "Unit 03 Forces" / "Unit 03 Lesson 03- Newton's 2nd Law.md").write_text(
        '---\nclass: "Physics"\ndue: "8:05 AM"\nposted: "Dec 3"\n---\n# Lesson 3\n', encoding="utf-8")
    (phys / "Unit 03 Forces" / "Unit 03 Lesson 01- What is Force.md").write_text(
        '---\nposted: "Nov 28"\ndue: "Dec 1, 8:05 AM"\n---\n', encoding="utf-8")
    s = Settings(vault_path=str(tmp_path / "Life"), classes=["Physics", "Spanish", "Homeroom"])
    return s


@pytest.fixture
def today():
    return date(2026, 12, 3)
