# Lesson Recorder

Records a class, transcribes it **locally** with Whisper while you record, turns the transcript
into polished study notes with Claude, and saves them into your Obsidian vault.

- **Types as it records.** A voice detector cuts the audio at natural pauses, and each sentence
  appears in the window 1–3 seconds after it's spoken. The transcript is ready less than a second
  after you press Stop.
- **Fixes words from context.** The notes always use your class vocabulary. With the optional
  API-key setup, Claude also re-reads each few sentences with the
  class's vocabulary (your vault note titles, unit names, Key Terms from past lesson notes, plus
  any extra terms you add in Settings) and the earlier part of the lesson. It corrects misheard
  terms ("new tons" → "newtons") and labels each sentence as teacher, student question,
  discussion or chatter. Questions show in blue and chatter is greyed out. Whisper's verbatim
  text is still kept for the raw transcript.
- Audio stays in RAM only. Nothing audio-related is ever written to disk.
- The transcript text (never audio) is autosaved every minute. If the app crashes, it offers to
  recover the transcript the next time it starts.
- The laptop is kept awake while recording.

## Setup (once)

1. **Python 3.12 ARM64.** In PowerShell: `py install 3.12-arm64`
2. **Claude sign-in (no extra cost).** Notes are written through your Claude Pro/Max plan using
   Claude Code, and count toward the plan's usage limits. Claude Code is installed at
   `%USERPROFILE%\.local\bin\claude.exe`. If it ever says you're signed out, open
   Settings > Notes > **Sign in**.
   *Optional, pay-per-use instead:* choose "API key" under Settings > Notes and put
   `ANTHROPIC_API_KEY=sk-ant-...` in `%LOCALAPPDATA%\LessonRecorder\.env`. Only this option turns
   on live word-fixing during class, which calls Claude every few sentences.
3. **Launch.** Double-click the **Lesson Recorder** shortcut on your Desktop (or `run.bat`). The first launch creates a virtual environment in
   `%LOCALAPPDATA%\LessonRecorder\venv` and installs the packages, which takes about a minute.
   The Whisper model (~29 MB for base.en) downloads the first time you press Start.

`run.bat --console` runs it with a console window, which is useful if something goes wrong.

## Using it

| Action | How |
|---|---|
| Pick the class | dropdown at the top. **Auto-detect class** lets Claude decide from what was said |
| Add a class | the **+** button next to the dropdown. It creates the class folder and home note in Obsidian and adds a link in `School 2026-27.md` under *Classes and clubs* |
| Start / stop | **Start** / **Stop** buttons, the tray icon menu, or **Ctrl+Alt+R** from any app |
| Pause | **Pause** (paused audio is not captured; the timer freezes) |
| Hide | close the window. The app keeps running in the tray, and the hotkey still works |
| Quit | tray icon > Quit |

After Stop, notes are written in the background. A dialog then offers **Open in Obsidian**.
You can start recording the next class while the previous notes are still being written.

### What gets saved

`<vault>\School 2026-27\<Class>\YYYY-MM-DD <Class> - <Short Topic>.md` containing:
frontmatter (date, class, topic, tags), a `Class: [[<Class>]]` line with links to matching topic
notes (`[[Tests and Quizzes]]`, `[[Labs]]`, `[[DBQ]]`…) and to today's assignment note if one is
found, a summary, sections per topic, key terms, LaTeX formulas, worked examples plus 2–3 new
practice problems in collapsible callouts, Mermaid diagrams, homework and due dates, 5 review
questions, and the raw transcript in a collapsed callout at the bottom.

A link to the new note is added under `## Lesson Notes` in the class home note
(`<Class>\<Class>.md`). The heading is created above the first section if it's missing. Nothing
existing is changed or removed, and the file's line endings are preserved.

**Teacher vs. students vs. chatter:** Whisper doesn't label speakers, so Claude sorts each passage
by its content: teacher instruction drives the notes, real student questions are kept with the
teacher's answers (`## Class Q&A`), on-topic group or classwork discussion is summarized
(`## Class Activities`), and off-topic chatter and classroom management are cut. Student names
never appear in the notes. Only the raw transcript callout keeps everything verbatim.

**Auto-detect class:** Claude picks the matching class from your list. If the lesson clearly
belongs to none of them, it names a new class. The app then creates that class in the vault and
adds it to your list. If Claude can't tell at all, the note goes to `Unsorted`. Whatever class a
note is saved to, the app makes sure the class has its folder, home note and index link.

**Assignment matching:** notes in the class folder whose frontmatter `posted:`/`due:` is today
(e.g. `posted: "Dec 3"`), or whose title shares at least two keywords with the lesson topic.

**If Claude can't be reached** (no internet, signed out, plan limit hit), you can Retry, or save a transcript-only note.
The transcript stays in autosave until a note is saved.

**48-hour cleanup:** audio is never stored. Transcript text is kept on the laptop
(`%LOCALAPPDATA%\LessonRecorder\autosave`) only until its note is in Obsidian. If a transcript is
still there 48 hours after the recording, the app saves it to Obsidian by itself: full notes if
Claude is reachable, otherwise a transcript-only note. Only then does it delete the local copy.
This check runs at startup and every hour. If saving fails, the copy is kept and tried again
later. Notes in Obsidian are never deleted.

**Something went wrong?** Errors are written to `%LOCALAPPDATA%\LessonRecorder\lesson_recorder.log`.

## Settings

The **Settings** button sets: vault path, school folder, Whisper model (`tiny.en` / `base.en` /
`small.en`), multilingual model and language for Spanish, Claude model and effort, hotkey,
microphone, CPU threads, and the class list. Settings are stored in
`%LOCALAPPDATA%\LessonRecorder\settings.json`.

- **Spanish** (and any class listed under *Multilingual classes*) uses the multilingual Whisper
  model with automatic language detection per chunk, which handles mixed English/Spanish.
- `small.en` is more accurate but ~3× slower than `base.en`. On a Snapdragon laptop it keeps up
  with live audio when the CPU isn't busy with other apps (screen recorders like Medal are heavy).
- The default Claude model is `claude-opus-5-5` with effort `medium`. Requests use server-side
  refusal fallback (`fallbacks: "default"`), so if the model declines a transcript, the API retries
  on a fallback model automatically.

## Why sherpa-onnx instead of faster-whisper / whisper.cpp?

On Windows ARM64 there are **no** wheels for `faster-whisper` (CTranslate2) or `pywhispercpp`, and
building whisper.cpp needs Visual Studio and CMake. `sherpa-onnx` ships a native `win_arm64` wheel
and runs the same OpenAI Whisper models (int8 ONNX exports) in-process. All dependencies were
checked for `cp312-win_arm64` (or pure-Python) wheels: PySide6-Essentials, numpy, sounddevice,
sherpa-onnx, anthropic, python-dotenv.

The global hotkey (`RegisterHotKey`) and keep-awake (`SetThreadExecutionState`) use plain `ctypes`,
so there are no extra native dependencies. Keep-awake prevents *idle* sleep. Closing the lid still
sleeps the laptop unless you change the lid action in Windows power settings.

## Files

```
run.bat                  launcher (creates venv on first run)
lesson_recorder/
  ui.py                  window, tray, settings dialog, background note jobs
  session.py             one recording: mic -> live transcription -> correction -> autosave
  audio.py               mic capture (RAM only), voice detection, resampling, chunking
  transcriber.py         Whisper via sherpa-onnx, model download, live worker thread
  transcript.py          thread-safe sentence list (raw, corrected, labeled)
  corrector.py           live context correction + teacher/question/chatter labels
  vocab.py               class vocabulary from your vault
  notes.py               Claude prompt + call, note post-processing, Mermaid checks/fixes
  vault.py               filenames, saving, home-note links, topic/assignment lookup
  pipeline.py            transcript -> note -> vault
  autosave.py            crash-safe transcript autosave and recovery
  winutils.py            global hotkey, keep-awake
tests/                   pytest suite (fake transcript, fake Claude client, temp vault)
scripts/e2e_check.py     end-to-end check with text-to-speech audio
```

## Tests

```powershell
& "$env:LOCALAPPDATA\LessonRecorder\venv\Scripts\python.exe" -m pytest -q tests
```

End-to-end (speaks a short lesson through the speakers and records it from the mic; add
`--inject` to feed the speech straight into the pipeline in RAM instead):

```powershell
& "$env:LOCALAPPDATA\LessonRecorder\venv\Scripts\python.exe" scripts\e2e_check.py --class Physics
```
