# Piano Transcription: a Claude Code skill

Turns a solo piano recording (a YouTube link or an audio file) into print-quality sheet music:
**PDF + MusicXML + MIDI**, with left/right hands, melody voice, triplets, compound meters, jazz and pop
chord symbols, section labels, key changes and a publisher-style title block. It also **checks the
score bar by bar against the recording**.

In Claude Code, just say:

> transcribe https://www.youtube.com/watch?v=…

## How it works

1. **Two transcription models**, [Transkun](https://github.com/Yujia-Yan/Transkun) and
   [ByteDance piano transcription](https://github.com/bytedance/piano_transcription), cross-checked
   against the audio spectrum. Notes both hear are kept. A note only one hears is kept only if its
   attack shows in the audio.
2. **Beats and downbeats** from [Beat This!](https://github.com/CPJKU/beat_this), aligned to bars
   with a Viterbi model that keeps one bar phase for the whole piece (tracker drift is common, odd
   bars are rare).
3. **Notation**: rhythm grid per beat (straight or triplet), pianist-style hand assignment, voices,
   pickup bars, ties for unwritable values, chord symbols (ii–V–I aware), keys, clefs.
4. **Verification**: every notated note is compared back to the recording. The report lists the bars
   most likely wrong, and `compare.wav` plays the recording in one ear and the score in the other.
5. **Engraving** with [Verovio](https://www.verovio.org/), printed to PDF by headless Chrome/Edge.

Claude then does what needs judgment: meter and bar-line checks, section labels, fixing flagged bars,
and proofreading every page, following [SKILL.md](SKILL.md).

## Measured accuracy

| Test | Reference | Result |
|---|---|---|
| Bach, Prelude in C (BWV 846), studio recording | Mutopia edition, 549 notes | **100% of notes in the right bar and 16th position, 35/35 bars exact**; hands 89% |
| Jazz ballad ("Have Yourself a Merry Little Christmas"), YouTube | the arranger's published sheet music | all 37 bar lines match; chord symbols 97% right root, 93% right root + quality; 100% of verified notes notated |

For comparison, on the Bach test Spotify's Basic Pitch scored 58% precision (about 390 extra
notes). Importing a MIDI into a notation app at one fixed tempo placed 6% of notes correctly. No
automatic transcription is perfect: the skill says which bars to check by ear.

## Install

Requires Windows (setup script is PowerShell), Python 3.10+, Node.js (for YouTube downloads),
and Chrome or Edge. About 3 GB of models and libraries.

```powershell
git clone https://github.com/micahchenn/piano-transcription-skill "$HOME\.claude\skills\piano-transcription"
powershell -ExecutionPolicy Bypass -File "$HOME\.claude\skills\piano-transcription\scripts\setup.ps1"
```

Without Claude, run the automatic part directly:

```powershell
& "$HOME\.piano-transcription\venv\Scripts\python.exe" -I "$HOME\.claude\skills\piano-transcription\scripts\transcribe.py" "<youtube url or audio file>" --out my-song
```

## Scripts

| Script | What it does |
|---|---|
| `transcribe.py` | the whole automatic pipeline, resumable, `--rebuild` after edits |
| `consensus.py` | merges the two models, checked against the spectrum |
| `beats.py` | beats and downbeats |
| `build_score.py` | notation: bars, rhythm, hands, voices, chords, keys → MusicXML |
| `verify.py` | bar-by-bar check against the recording, listening files |
| `engrave.py`, `proof_pages.py` | PDF and page images |
| `melody_map.py`, `score_bars.py`, `notes_at.py` | readouts for labelling sections and fixing bars |
| `grade_reference.py`, `grade_chords.py` | grading against a reference edition |
| `enrich_chords.py` | "richer chords" edition: jazz colour tones inside the voicings, kept playable |
| `make_version.py` | one command: arranged version (richer chords, intro, tag), engraved, checked, with playback |
| `insert_bars.py`, `play_score.py` | add a composed intro/tag to a score; hear any score at a steady tempo |

## Rights

Transcribe recordings for your own study. An arrangement is usually the arranger's copyright even
when the tune is public domain. If the performer sells their sheet music, buy it to support them,
and don't share or sell a transcription without permission.
