"""Transcript -> polished Obsidian study note (Claude API + local post-processing)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from .vault import parse_frontmatter, sanitize_filename

# Models that accept the server-side refusal fallback (`fallbacks: "default"`).
_FALLBACK_MODELS = ("claude-opus-5-5", "claude-opus-5", "claude-fable-5", "claude-sonnet-5-5")

SYSTEM_PROMPT = """\
You turn raw, automatically transcribed high-school class lessons into polished study notes \
for an Obsidian vault. The transcript comes from a laptop microphone in a classroom, so expect \
misheard words, missing punctuation, cross-talk and filler. Fix transcription errors using the \
subject's context, drop filler and off-topic chatter, and never invent facts the teacher did not \
say (new practice problems are the one place you create content, and they must be correct).

The transcript has no speaker labels and mixes several kinds of speech. Before writing, sort every \
passage by who is talking and why, using wording, context and turn-taking cues:
- Teacher instruction (explanations, examples, directions, announcements): the core of the notes.
- Student questions about the material, and the teacher's answers: keep them. Put substantive \
ones in a `## Class Q&A` section (after Worked Examples) as `- **Q:** ... **A:** ...`, rephrased \
cleanly; fold a trivial clarification into the relevant topic section instead.
- Classwork discussion (group work, students working problems aloud, debate or discussion \
prompts): keep only the on-topic substance - the task, the ideas raised, the conclusions - \
summarized, never as dialogue. Describe it under `## Class Activities` if there was any.
- Off-topic student chatter (side conversations, jokes, gossip, weekend plans, phones, \
personal remarks about classmates), classroom management ("sit down", "phones away") and \
logistics noise: cut it entirely. Never mention it, quote it, or name students from it.
- Never record students' names or personal details in the notes; say "a student asked".
If a passage is ambiguous, keep it only if it teaches something about the subject.

Return ONLY the Markdown note, no preamble and no code fence around the whole note. Use exactly \
this structure, in this order:

1. YAML frontmatter:
---
date: YYYY-MM-DD
class: "<class name>"
topic: "<short topic, 2-6 words, no special characters>"
tags: [lesson-notes, <class-tag>, <2-4 topic tags in kebab-case>]
---
2. First line after the frontmatter: `Class: [[<class name>]]` followed by ` · [[<Topic note>]]` \
for each listed topic note that genuinely matches this lesson (e.g. [[Tests and Quizzes]] if a \
test or quiz is mentioned, [[Labs]] for a lab, [[DBQ]] for a document-based question). Only use \
topic note names from the provided list.
3. `# <Title>` then a one-paragraph `## Summary`.
4. One `##` section per topic covered, with clean, well-organised bullet points (sub-bullets for \
detail). Use **bold** for important ideas.
5. `## Key Terms` - bullet list formatted `- **Term**: definition`.
6. Formulas in LaTeX: inline `$...$`, display `$$...$$` on their own lines. Use LaTeX for every \
math or physics expression (variables, units, equations).
7. `## Worked Examples` - the teacher's examples, cleaned up and solved step by step. Then \
`### Practice Problems` with 2-3 NEW problems of similar difficulty, each written as:
> [!example]- Practice 1: <short title>
> <problem statement>
>
> > [!success]- Answer
> > <step-by-step solution, final answer in bold>
   (For subjects without calculations, make the practice items short-answer, analysis or \
application questions with model answers in the same callout format.)
8. Visuals: 1-3 Mermaid diagrams where they genuinely help (a `timeline` for history, a \
`flowchart` for a process or cause-and-effect in science, a `mindmap` or `flowchart` concept map \
for English/religion/Spanish). Put each in a ```mermaid fenced block under a fitting heading.
9. `## Homework and Due Dates` - every assignment, test, quiz or deadline mentioned, with dates if \
given. If none were mentioned, write "- None mentioned in class."
10. `## Questions to Review` - exactly 5 self-quiz questions, each as:
> [!question]- <question>
> <answer>

Do NOT include the raw transcript; the app appends it.

Mermaid rules (the diagram must render in Obsidian's Mermaid 10/11 - invalid syntax is a failure):
- flowchart: start with `flowchart TD` or `flowchart LR`. Node ids are plain letters/digits \
(A, B1). ALWAYS put node text in double quotes: A["Text here"], B{"Decision?"}, C("Rounded"). \
Never use double quotes inside the text. Edge labels: A -->|"label"| B. No LaTeX, no $ in diagrams.
- timeline: start with `timeline`, optional `title ...`, then lines `    1787 : Constitutional Convention`. \
Do not use colons inside the event text. Use `section` lines to group periods if useful.
- mindmap: start with `mindmap`, then `  root((Main idea))`, children indented with spaces only. \
Child text must not contain parentheses, brackets, braces, colons or quotes.
- No HTML, no comments, no `%%`, no semicolons at line ends, no blank lines inside a diagram.
- For Spanish class: notes in English, with Spanish vocabulary/phrases kept in Spanish and \
translated (include accents correctly).
"""


@dataclass
class NoteRequest:
    class_name: str
    day: date
    transcript: str
    topic_notes: list[str]
    multilingual: bool = False
    vocabulary: list[str] = field(default_factory=list)
    # When set, the class is unknown: Claude picks one of these (or names a new one).
    class_options: list[str] = field(default_factory=list)


def build_user_message(req: NoteRequest) -> str:
    topics = ", ".join(req.topic_notes) if req.topic_notes else "(none)"
    if req.class_options:
        opts = "; ".join(req.class_options)
        return (f"Class: UNKNOWN - decide it from the transcript.\nMy classes: {opts}\n"
                "Pick the class this lesson belongs to and use its exact name in the frontmatter "
                "`class:` field and the `Class: [[...]]` line. Only if it clearly fits none of them, "
                "invent a short course-style name (2-4 words, e.g. \"Chemistry\" or \"Driver's Ed\") "
                "and use that instead.\n"
                f"Date: {req.day.isoformat()}\nTopic notes available to link: {topics}\n\n"
                f"<transcript>\n{req.transcript.strip()}\n</transcript>")
    lang = ("\nThis is a language class: the transcript mixes English and Spanish.\n"
            if req.multilingual else "")
    vocab = (f"Class vocabulary (use these spellings): {'; '.join(req.vocabulary)}\n"
             if req.vocabulary else "")
    labels = ("Lines starting with [teacher], [question], [discussion] or [chatter] were already "
              "labeled during class; treat the labels as strong hints, not certainties.\n"
              if re.search(r"^\[(teacher|question|discussion|chatter)\] ", req.transcript, re.M) else "")
    return (f"Class: {req.class_name}\nDate: {req.day.isoformat()}\n"
            f"Topic notes available to link: {topics}\n{vocab}{lang}{labels}\n"
            f"<transcript>\n{req.transcript.strip()}\n</transcript>")


# ------------------------------------------------------------------ Claude call
class NoteGenerationError(RuntimeError):
    pass


def call_claude(system: str, user: str, model: str, effort: str = "medium", client=None,
                backend: str = "api") -> str:
    """Return Claude's text answer.

    backend="subscription": runs Claude Code headless on your signed-in Claude plan.
    backend="api": streams a Messages API request billed to ANTHROPIC_API_KEY.
    """
    if backend == "subscription" and client is None:
        from . import claude_code
        try:
            return claude_code.run(system, user, model, effort)
        except claude_code.ClaudeCodeError as e:
            raise NoteGenerationError(str(e)) from e

    import anthropic

    client = client or anthropic.Anthropic()
    kwargs = dict(model=model, max_tokens=32000, system=system,
                  messages=[{"role": "user", "content": user}])
    if effort and not model.startswith("claude-haiku-4"):
        kwargs["output_config"] = {"effort": effort}
    if model.startswith(_FALLBACK_MODELS):
        # Server-side fallback: if the primary model declines, the API reruns on a fallback model.
        kwargs.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    try:
        with client.beta.messages.stream(**kwargs) as stream:
            msg = stream.get_final_message()
    except anthropic.AuthenticationError as e:
        raise NoteGenerationError("Invalid ANTHROPIC_API_KEY (check your .env file).") from e
    except anthropic.NotFoundError as e:
        raise NoteGenerationError(f"Unknown Claude model '{model}' (check Settings).") from e
    except anthropic.RateLimitError as e:
        raise NoteGenerationError("Claude API rate limit hit; try again in a minute.") from e
    except anthropic.APIStatusError as e:
        raise NoteGenerationError(f"Claude API error {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise NoteGenerationError("Can't reach the Claude API (no internet?).") from e
    if msg.stop_reason == "refusal":
        raise NoteGenerationError("Claude declined to process this transcript.")
    text = "".join(b.text for b in msg.content if b.type == "text").strip()
    if not text:
        raise NoteGenerationError(f"Empty response from Claude (stop_reason={msg.stop_reason}).")
    if msg.stop_reason == "max_tokens":
        text += "\n\n> [!warning] Notes were cut off (output limit reached).\n"
    return text


def generate_note_markdown(req: NoteRequest, model: str, effort: str = "medium", client=None,
                           backend: str = "api") -> str:
    raw = call_claude(SYSTEM_PROMPT, build_user_message(req), model, effort, client, backend)
    raw = strip_outer_fence(raw)
    problems = mermaid_problems(fix_mermaid(raw))
    if problems:
        raw = repair_mermaid(raw, problems, model, client, backend)
    return raw


# ------------------------------------------------------------------ post-processing
def strip_outer_fence(md: str) -> str:
    m = re.match(r"^\s*```(?:markdown|md)?\s*\n(.*)\n```\s*$", md, re.S)
    return m.group(1) if m else md.strip()


def _yaml_quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', "'") + '"'


def class_tag(class_name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", class_name.lower()).strip("-") or "class"


def topic_from_note(md: str) -> str:
    fm, body = parse_frontmatter(md)
    topic = fm.get("topic", "").strip()
    if not topic:
        h = re.search(r"^#\s+(.+)$", body, re.M)
        topic = h.group(1).strip() if h else "Lesson"
    return sanitize_filename(topic, 60)


def detect_class(md: str, classes: list[str]) -> tuple[str, bool]:
    """(class name, is_new) from the model's note. Matches your list case-insensitively."""
    fm, body = parse_frontmatter(md)
    candidates = [fm.get("class", "")]
    m = re.search(r"^Class:\s*\[\[([^\]|#]+)", body, re.M)
    if m:
        candidates.append(m.group(1))
    lookup = {re.sub(r"\W+", "", c.lower()): c for c in classes}
    for cand in candidates:
        key = re.sub(r"\W+", "", cand.split("/")[-1].lower())
        if key in lookup:
            return lookup[key], False
    for cand in candidates:
        name = sanitize_filename(cand.split("/")[-1], 40) if cand.strip() else ""
        if name and name.lower() not in ("unknown", "lesson", "class"):
            return name, True
    return "Unsorted", True


def raw_transcript_callout(transcript: str) -> str:
    lines = ["> [!quote]- Raw transcript"]
    paras = [p.strip() for p in re.split(r"\n\s*\n", transcript.strip()) if p.strip()]
    if not paras:
        paras = ["(empty transcript)"]
    for i, p in enumerate(paras):
        if i:
            lines.append(">")
        lines.extend(f"> {l}" for l in p.splitlines())
    return "\n".join(lines)


def finalize_note(md: str, class_name: str, day: date, transcript: str,
                  topic_notes: list[str], assignment_note: str | None = None) -> str:
    """Make the note structurally correct regardless of what the model returned.

    - frontmatter with date/class/topic/tags (model values kept when present)
    - first line `Class: [[<class>]]` + only *existing* topic-note links (+ assignment link)
    - Mermaid auto-fixes
    - exactly one raw-transcript callout at the very bottom
    """
    md = strip_outer_fence(md).replace("\r\n", "\n")
    fm, body = parse_frontmatter(md)
    topic = fm.get("topic") or topic_from_note(md)
    tags_raw = fm.get("tags", "")
    tags = [t.strip().strip("'\"") for t in tags_raw.strip("[]").split(",") if t.strip()]
    for t in ("lesson-notes", class_tag(class_name)):
        if t not in tags:
            tags.insert(0 if t == "lesson-notes" else 1, t)
    tags = [re.sub(r"\s+", "-", t) for t in tags]
    frontmatter = "\n".join([
        "---",
        f"date: {day.isoformat()}",
        f"class: {_yaml_quote(class_name)}",
        f"topic: {_yaml_quote(topic)}",
        f"tags: [{', '.join(tags)}]",
        "---",
    ])

    # Drop any transcript callout the model added; we append the authoritative one.
    body = re.sub(r"\n?> \[!quote\][-+]? Raw transcript.*\Z", "", body, flags=re.S | re.I)
    body = body.strip("\n")

    # Class line: keep the model's matching topic links if valid, then rebuild it.
    lines = body.split("\n")
    first_idx = next((i for i, l in enumerate(lines) if l.strip()), None)
    linked = []
    if first_idx is not None and lines[first_idx].lstrip().lower().startswith("class:"):
        for name in re.findall(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]", lines[first_idx]):
            name = name.strip()
            if name in topic_notes and name not in linked:
                linked.append(name)
        del lines[first_idx]
    class_line = f"Class: [[{class_name}]]" + "".join(f" · [[{t}]]" for t in linked)
    if assignment_note:
        class_line += f" · Assignment: [[{assignment_note}]]"
    body = "\n".join(lines).strip("\n")

    body = fix_mermaid(body)
    return (f"{frontmatter}\n{class_line}\n\n{body}\n\n"
            f"{raw_transcript_callout(transcript)}\n")


def transcript_only_note(class_name: str, day: date, transcript: str,
                         topic: str = "Lesson transcript") -> str:
    """Fallback when the Claude API is unavailable: still save the text."""
    md = (f"---\ntopic: \"{topic}\"\n---\nClass: [[{class_name}]]\n\n# {topic}\n\n"
          "> [!warning] Study notes could not be generated (Claude API unavailable). "
          "The transcript is saved below.\n")
    return finalize_note(md, class_name, day, transcript, [])


# ------------------------------------------------------------------ Mermaid
MERMAID_TYPES = ("flowchart", "graph", "sequenceDiagram", "classDiagram", "stateDiagram",
                 "stateDiagram-v2", "erDiagram", "timeline", "mindmap", "journey", "gantt",
                 "pie", "quadrantChart", "gitGraph", "xychart-beta")
_MERMAID_BLOCK = re.compile(r"```mermaid[ \t]*\n(.*?)\n```", re.S)


def mermaid_blocks(md: str) -> list[str]:
    return _MERMAID_BLOCK.findall(md)


def _quote_flowchart_labels(code: str) -> str:
    """A[Text (x)] -> A["Text (x)"] for unquoted labels containing risky characters."""
    shapes = [(r"\[\[", r"\]\]"), (r"\(\(", r"\)\)"), (r"\[", r"\]"), (r"\{", r"\}"), (r"\(", r"\)")]

    def fix_line(line: str) -> str:
        for op, cl in shapes:
            pat = re.compile(rf"(\b[A-Za-z][\w-]*){op}(?!\")([^\"\n]*?){cl}(?=\s|$|-|=|\.|&|;|:::)")

            def repl(m):
                label = m.group(2)
                if re.search(r"[()\[\]{}:;,<>/#&|=@%]", label) or "$" in label:
                    o = op.replace("\\", "")
                    c = cl.replace("\\", "")
                    return f'{m.group(1)}{o}"{label}"{c}'
                return m.group(0)
            line = pat.sub(repl, line)
        return line
    return "\n".join(fix_line(l) for l in code.split("\n"))


def _fix_block(code: str) -> str:
    lines = [l.rstrip().rstrip(";") if not l.strip().startswith("%%") else "" for l in code.split("\n")]
    lines = [l for l in lines if l.strip()]  # blank lines break mindmap/timeline parsing
    code = "\n".join(lines)
    first = lines[0].strip() if lines else ""
    if first.startswith(("flowchart", "graph")):
        code = _quote_flowchart_labels(code)
    if first.startswith("mindmap"):
        out = [lines[0]]
        for l in lines[1:]:
            indent = len(l) - len(l.lstrip(" \t"))
            text = l.strip()
            if text.startswith("root"):
                out.append(" " * indent + text)
            else:
                out.append(" " * indent + re.sub(r'[()\[\]{}:"]', "", text).strip())
        code = "\n".join(out)
    return code


def fix_mermaid(md: str) -> str:
    return _MERMAID_BLOCK.sub(lambda m: f"```mermaid\n{_fix_block(m.group(1))}\n```", md)


def _balanced(code: str) -> bool:
    stack, pairs = [], {")": "(", "]": "[", "}": "{"}
    in_q = False
    for ch in code:
        if ch == '"':
            in_q = not in_q
        elif in_q:
            continue
        elif ch in "([{":
            stack.append(ch)
        elif ch in ")]}":
            if not stack or stack.pop() != pairs[ch]:
                return False
    return not stack and not in_q


def mermaid_problems(md: str) -> list[str]:
    """Cheap structural checks; catches the mistakes LLMs make most often."""
    problems = []
    for i, code in enumerate(mermaid_blocks(md), 1):
        lines = [l for l in code.split("\n") if l.strip()]
        if not lines:
            problems.append(f"diagram {i}: empty")
            continue
        head = lines[0].strip().split()[0] if lines[0].strip() else ""
        if head not in MERMAID_TYPES:
            problems.append(f"diagram {i}: unknown diagram type '{head}'")
            continue
        if head in ("flowchart", "graph"):
            if not _balanced(code):
                problems.append(f"diagram {i}: unbalanced brackets or quotes")
            if "$" in code:
                problems.append(f"diagram {i}: LaTeX/$ inside a flowchart")
            if len(lines) < 2:
                problems.append(f"diagram {i}: no nodes")
        elif head == "timeline":
            for l in lines[1:]:
                s = l.strip()
                if not (s.startswith(("title ", "section ", ":")) or " : " in s or s.endswith(":")
                        or re.match(r"^[^:]+:\s*\S", s)):
                    problems.append(f"diagram {i}: timeline line without 'period : event': {s[:40]}")
                    break
        elif head == "mindmap":
            if len(lines) < 2 or not lines[1].strip().startswith("root"):
                problems.append(f"diagram {i}: mindmap needs a root node on line 2")
            if "\t" in code:
                problems.append(f"diagram {i}: tabs in mindmap indentation")
    return problems


def repair_mermaid(md: str, problems: list[str], model: str, client=None, backend: str = "api") -> str:
    """One follow-up request that rewrites only the broken diagrams."""
    blocks = mermaid_blocks(md)
    listing = "\n\n".join(f"Diagram {i}:\n```mermaid\n{b}\n```" for i, b in enumerate(blocks, 1))
    prompt = ("These Mermaid diagrams from a study note have syntax problems:\n"
              + "\n".join(f"- {p}" for p in problems)
              + f"\n\n{listing}\n\nReturn every diagram, fixed, in the same order, each in its own "
              "```mermaid block and nothing else. Follow the Mermaid rules from your instructions.")
    try:
        fixed = mermaid_blocks(call_claude(SYSTEM_PROMPT, prompt, model, "low", client, backend))
    except NoteGenerationError:
        return md
    if len(fixed) != len(blocks):
        return md
    it = iter(fixed)
    return _MERMAID_BLOCK.sub(lambda m: f"```mermaid\n{next(it)}\n```", md)
