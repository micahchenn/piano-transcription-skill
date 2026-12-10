---
name: piano-transcription
description: Turn a solo piano recording (YouTube link or audio file) into accurate, print-quality sheet music — PDF + MusicXML + MIDI — with correct left/right hands, melody voice, triplets, 6/8 and other compound meters, jazz and pop chord symbols, section labels (Intro/Verse/Refrain), key changes and a publisher-style title block, checked bar by bar against the recording. Use when the user says "transcribe" with a YouTube link or audio file, or wants sheet music, a transcription, a score or chords from a piano recording or video. Also makes arranged versions of a transcription (richer jazz chords, a new intro, a tag ending) when the user asks for a version, touch-ups or richer chords.
---

# Piano recording → publishable sheet music

Pipeline: two state-of-the-art transcription models cross-checked against the audio, a neural
beat/downbeat tracker, pianist-style hand assignment, then **a bar-by-bar check of the finished score
against the recording**, fixes, and Verovio engraving printed to PDF by headless Chrome.

Scripts are in `scripts/` next to this file (call it `$K`). Work in a scratch folder; keep downloads in
their own empty directory. Solo piano only. Meters: x/4 and compound 6/8, 9/8, 12/8.

## Quick start: "transcribe <link>"

When the user says "transcribe" (or asks for sheet music) and gives a link or file, that is the whole
request: don't ask questions first. The link is the go-ahead to download it. Then:
1. If `~/.piano-transcription/venv` is missing, run setup (step 0) first.
2. Run everything automatic in one command, in the background (≈ 2–4 min per minute of audio on CPU):
   ```bash
   $P $K/transcribe.py "<url or audio file>" --out <scratch>/<song-slug>
   ```
   It downloads the audio and video info, runs Transkun + ByteDance + the beat tracker in parallel,
   builds the consensus, the score, the bar-by-bar check, the PDF and proof page images. It writes
   piece.json / print.json with the title and performer, and prints a summary (agreement, match %,
   bars of unusual length, flagged bars). If the description mentions sheet music, it says so: tell the user.
3. Then the judgment steps only Claude can do, editing piece.json / print.json and running
   `transcribe.py ... --rebuild` after each change:
   - meter / beat-unit check (step 3) and the bar-line check: bars of unusual length, or a melody
     whose strong notes land off beat 1, mean the bar phase is wrong (see "Bar alignment" below);
   - section labels from the melody map (step 5), composer in print.json's credit_right
     (`"Music by …\nAs performed by …"`; skip for traditional tunes);
   - the fix loop on flagged bars (step 7);
   - proofread every proof page (step 8), then deliver (step 9).
The numbered steps below are what transcribe.py runs, and how to redo or fix any one of them.

## How accurate this is (and how professionals reach "100%")

Be honest with the user about this. No automatic system is 100% right:
- **Notes (pitch + onset)**: the best piano models score ~96–97% note F1 on studio benchmarks
  (MAESTRO). On other recordings they score lower (~88% reported cross-dataset), worst with reverb,
  phone audio, other instruments or talking. Two models that agree are much more reliable than one.
- **Notation** (rhythm, hands, voices, spelling) is where most of the remaining errors are. The audio
  doesn't say which hand played a note.
- **Industry practice** (publisher transcriptions, Musicnotes/Hal Leonard-style editions): software
  draft → a musician checks every bar by ear against the recording, slowed down → a second proofread of
  the engraved pages. Steps 6–8 below follow this: verify.py finds the bars most likely wrong,
  Claude fixes what the evidence settles, and the user's own ear makes the final call on the few bars
  it flags as uncertain.
- If the performer sells official sheet music of the arrangement, that is the only way to get it
  exactly as written. Say so when the user needs it to be exact.

**Measured, test 1** (Dec 2026, real studio recording with a known score: Bach Prelude in C, BWV 846,
Kimiko Ishizaka's public-domain recording vs the Mutopia edition, 549 notes / 35 bars, graded by
`scripts/grade_reference.py`: same bar, same 16th position, same pitch):

| Notes from → notated by this skill | exact notes (recall / precision) | perfect bars | hands |
|---|---|---|---|
| **consensus (this skill)** | **100% / 100%** | **35/35** | 89% |
| Transkun alone | 99.8% / 100% | 34/35 | 88% |
| ByteDance alone | 100% / 98.9% | 32/35 | 88% |
| Spotify Basic Pitch | 99.1% / 58.1% (≈390 extra notes) | 0/35 | 75% |
| Basic Pitch MIDI imported at one fixed tempo (MIDI → notation app) | 6% / 3.5% | 0/35 | – |

verify.py on that score: 32/35 bars with no significant flag. The flagged bars included the
one that was wrong before the last fix. Hands are the weakest part: the audio can't tell which hand
played a note, and Bach's split follows notation convention. A clean studio recording with steady
16ths is a favourable case, so expect more flags on live, reverberant or rubato-heavy recordings.
Re-run this benchmark after changing build_score.py (reference MIDI: mutopiaproject.org piece 5).

**Measured, test 2** (Dec 2026, a rubato solo-piano jazz ballad from YouTube, "Have Yourself a Merry
Little Christmas" by Alpha Piano Studio, against the arranger's own published sheet music, 37 bars):
- Bar lines: all 37 bars start where the publisher's do. Before the fixes below, the beat tracker's
  downbeats drifted half a bar for 12 bars and a held chord swallowed beats at the end.
- Chord symbols (`grade_chords.py`, per half bar): root 97%, root + quality 93% (was 82% / 70%).
- Notes and rhythms in the melody and bass match the edition in the bars compared by eye, including
  triplets, octave 16ths and ties. Differences left are voicing details (an inner note's length,
  an LH anticipation written tied across the bar). Model agreement 98%. Notation matches the
  verified notes 100%.
What that test taught (now built in): one bar phase for the whole piece; tracker gaps up to two bars;
held final chords as fermatas, not silent beats; pickup bars printed short; note values no single note
can show split and tied at the beat; every triplet bracketed; relative keys never printed as a key
change; jazz chord types; a soft re-strike of a held note needs a real attack.

## 0. Setup (once per machine, ~3 GB)

```powershell
powershell -ExecutionPolicy Bypass -File "$K\setup.ps1"        # venv at ~\.piano-transcription
```
Below, `$VENV` = `~/.piano-transcription/venv` and `$P` = `$VENV/Scripts/python.exe -I`. Gotchas already handled:
- `transkun` installs a CPU-only torch. Fine (7 min of audio ≈ 10 min CPU). Only reinstall a CUDA torch if speed matters.
- ByteDance's downloader needs `wget` (absent on Windows): setup.ps1 fetches the checkpoint with curl.
- No system ffmpeg needed: yt-dlp uses `imageio-ffmpeg`'s binary; load WAV with librosa, not `load_audio`.
- Long steps (transcription) → run in the background, don't block on a 10-minute timeout.

## 1. Get audio

A link the user asked you to transcribe is the go-ahead to download it. If you picked the source
yourself, ask first. Get the best source you can: the original upload (not a re-upload), no talking
over the music. transcribe.py does this step. By hand:
```bash
FF=$($P -c "import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())")
$VENV/Scripts/yt-dlp --js-runtimes node --no-playlist -f bestaudio -x --audio-format wav --ffmpeg-location "$FF" \
  -o "dl/audio.%(ext)s" --print-to-file "%(title)s | %(duration)s s | %(uploader)s" dl/info.txt "<url>"
```
Record title and performer from info.txt for the credit line. Read the description first
(`--skip-download --print "%(description)s"`): if the channel sells sheet music of this arrangement,
tell the user. That is the exact edition, and their transcription is for personal use only.
YouTube now needs a JavaScript runtime to unlock audio (HTTP 403 without one): setup installs
`yt-dlp[default]` (the solver). `--js-runtimes node` uses Node.js. If Node isn't installed, use
deno (`winget install DenoLand.Deno`, then drop the flag; deno is the default).

## 2. Transcribe twice, keep what's verified

```bash
$VENV/Scripts/transkun dl/audio.wav transkun.mid                                  # primary (most accurate)
$P $K/transcribe_bytedance.py dl/audio.wav bytedance.mid ~/.piano-transcription/bytedance_note_F1=0.9677_pedal_F1=0.9186.pth
$P $K/consensus.py dl/audio.wav transkun.mid bytedance.mid consensus.mid
```
Expect ~99% agreement on a clean recording. consensus.py keeps agreed notes plus single-model notes
whose onset shows in the spectrum (CQT). It drops single-model notes under 30 ms (ByteDance emits
10 ms "notes" for overtones), and a single-model re-strike of a key Transkun holds straight through
needs a typical attack (median rise), not just a detectable one. ByteDance's own "holds" don't count
for that, because its note lengths include the pedal. Report the agreement numbers to the user: they are the
evidence that the pitches are right. If agreement is below ~90%, warn: noisy recording, not solo
piano, or pedal blur. Expect more flags in step 6 then.

## 3. Beats and downbeats

```bash
$P $K/beats.py dl/audio.wav beats.npz
```
Beat This! gives beats and real downbeats. Don't use librosa's beat tracker: on slow, rubato piano it
locks onto eighth notes (double tempo) and drifts bar phase. Missing beats at fermatas and free-time
intros are fine: build_score.py fills gaps by timing and lists those bars as `uncertain_bars`.
**Meter check**: if beats.py reports ~2 or 4 beats per bar but the music clearly moves in groups of
three 8ths (lilting, barcarolle, many hymns like "Silent Night"), it is compound: set `"meter": "6/8"`
(or 9/8, 12/8). The tracker's beat is then the dotted quarter. If it reports 3 beats per bar at a fast
tempo with 8ths in threes, it may be 6/8 tracked at the 8th: halve the tempo and try `"6/8"`.
**Beat-unit check**: build once and read melody_map against the tune. If a phrase the standard
sheet music writes in quarters (e.g. "Jingle Bells" verse G E D C) fits in 2 tracked beats, the
tracker is counting half notes (fast 4/4, cut time, stride): set `"meter": "4/4", "beat_ql": 2`.
The tempo mark is then printed per quarter.
**Slow pieces: the opposite slip.** On a slow hymn the tracker can lock onto the half note and
mark nearly every beat a downbeat (Joy to the World, Selah, Dec 2026: beats 1.45 s apart, real quarter
0.71 s, printed as 4/4 at ♩=42). Signs: the tune's dotted rhythms come out bent, and many quick notes
just before a beat look like grace notes. Check the beat length against the tune (a hymn quarter is
usually 0.5–0.9 s). Fix: split each beat at its midpoint, snapped to the strongest onset near it, then
set downbeats every 2 or 4 quarters from a known one, and use the hymnal's meter (ANTIOCH: 2/4).

## 4. Build the score

```bash
echo '{"title": "<Song>", "tempo_text": "Gently"}' > piece.json     # everything else auto
$P $K/build_score.py consensus.mid beats.npz score.musicxml piece.json
$P $K/melody_map.py score.musicxml          # one line per bar: start time, melody, chords, keys
```
piece.json options: `meter` ("3/4", "6/8"…), `beat_ql`, `triplets` ("auto" | "off" | "all" for swing/triplet
feel), `keys` (`[[1,"D"],[79,"E"]]`), `sections`, `tempo_text`, `tempo_bpm`, `irregular_bars` (true
only when the music really has a 2/4 bar etc.), plus the fixes in step 7
(`edits`, `hand_split`). Besides the MusicXML it writes `score.musicxml.json` (chords, keys, bar start
times, uncertain bars, triplet bars) and `score.musicxml.timed.mid` (the notated notes mapped back to
recording time, used by verify.py).

What build_score.py does (tune here if something reads wrong):
- **Bar alignment**: Viterbi over bar phase using downbeats + bass weight. A tracker interval may
  span up to two bars (it skips beats under held chords). **The whole piece keeps one bar phase**:
  published music almost never changes bar length mid-piece, while the tracker's downbeats often
  drift half a bar for a dozen bars. So an interval notated as more or fewer beats than elapsed is
  very costly, and the phase most of the evidence supports wins. `"irregular_bars": true` lifts this
  for music that really has odd bars. The last two bars are exempt (final ritardando / fermata), and
  there a beat invented where nothing is played costs extra, so a long held chord stays one slow
  beat. The starting phase is free: a first bar that starts with whole beats of rest in both hands is
  printed short, as a pickup.
  The tempo it judges intervals by is folded to the piece's median beat, so when the tracker slips
  into counting every other beat (it did for the last 8 bars of the Bach test) no bars are lost.
  Beats the tracker skipped are placed on the nearest played onset, not on a straight line. When
  the tracker counts twice as fast for a passage (it did for ~10 bars of a stride "Jingle Bells"),
  its in-between beats are dropped first (never a downbeat), so those bars aren't half length.
  After building, check `bar_times` in score.musicxml.json: bars should all be about the same length.
- **Rolled chords**: onsets within 70 ms are merged.
- **Even subdivisions**: a beat with exactly 4 (or 3 in triplet beats) roughly even attacks is
  notated as even 16ths (triplets) however much the tempo stretches inside it (ritardando).
- **Rhythm grid, per beat**: straight (8ths, 16ths when clearly) or triplet (8th-triplets), chosen
  per beat by which grid fits the played onsets; lone ambiguous offbeats follow neighbouring triplet
  beats. Compound meters use thirds (and sixths when clearly) of the dotted-quarter beat.
- **Hands**: Viterbi over the split point of each chord. Span ≤ an octave (10th max), ≤5 notes/hand,
  no crossing, melody (top) in RH, bass in LH. A hand covers an octave without moving (notes inside
  its current window are free), each note prefers the hand that just played nearest to it, runs of
  single notes stay in one hand, a lone note under a melody note the RH is still holding goes to
  the free LH, and a note held a beat or more while faster notes play above it is a held lower voice (LH).
- **Anticipations**: accompaniment notes a 16th before a beat are moved onto the beat, but only
  when the music around them isn't moving in 16ths (then they are real notes: Bach, Alberti bass).
- **Voices**: RH melody held as stems-up voice 1, moving inner notes as voice 2. LH likewise: held
  bass as stems-down voice 1, notes moving above it as voice 2. A second voice appears only under/over
  a note held a beat or more. Brief finger-legato overlaps aren't notated. Under pedal, notes last
  until the next note in their voice (no 16th fragments / stray rests).
- **Chord symbols**: template matching (triads, 7, maj7, m7, m7b5, dim, dim7, +, sus4, 7sus4, sus2,
  add9, slash bass). Evidence is pooled over each half bar, so a sus4 or passing tone resolving within
  it stays one chord. Changes are preferred on beats 1 and 3. A low note struck on the beat counts
  strongly as the root (jazz/pop left hands state the root and leave it out of the voicing). Root
  motion up a fourth (ii–V–I) gets a small bonus. A major chord resolving up a fourth whose ♭7 is
  played is written as a 7. Melody notes are down-weighted, with a diatonic prior, and one-beat
  chromatic passing chords are dropped.
- **Note values**: a duration no single note can show (an 8th tied into a triplet beat) is split at
  the beat and tied, never printed as a nested tuplet. Rests are filled beat by beat, and every
  triplet group gets its bracket and "3".
- **Keys**: auto (8-bar windows, a change must persist, and relative keys like A♭ major / F minor,
  which share a signature, are never a printed change) or `"keys"`.
- **LH clef**: switches to treble while the left hand sits above middle C.

## 5. Label the form

Read melody_map output against the tune (hymns: phrase A, A, refrain, 8 bars each with a pickup).
Put marks on the first full bar of each phrase (after the pickup). Typical:
`"sections": {"1":"Intro","13":"Verse 1","29":"Refrain","37":"Verse 2", ..., "147":"Final Refrain"}`.
Double barlines are added before each mark automatically. Add to piece.json and rebuild. If the user
asks to compress, only use repeats where the bars are note-for-note identical. Arrangements usually vary.

## 6. Verify against the recording (required)

```bash
$P $K/verify.py dl/audio.wav consensus.mid score.musicxml --models transkun.mid bytedance.mid --out review
```
Writes `review/report.md`: summary numbers, then the bars most likely wrong, worst first. Every flag
gives a time in seconds and a pitch:
- `dropped` / `added`: the notation lost a verified note or invented one (from merging repeated
  notes or quantizing). Should be 0. Fix the cause in build_score settings.
- `moved`: notated rhythm > 1/5 beat from where it was played. Usually a wrong grid (triplet vs
  straight) or a beat-tracker slip. Check `triplets` and the meter.
- `missing?`: a strong piano attack in the spectrum that no note (or overtone of a note) explains.
  Possibly a note both models missed, often in thick chords or repeated notes.
- `weak?`: a kept note with ~15 dB less energy than typical that only one model heard. Possibly a
  ghost note. (Soft notes both models heard, like quiet chord tones, are not flagged.)
- `models`: only one model heard it (kept or dropped by consensus).
- `rhythm?`: the tracker merged beats, or skipped beats where nothing was played (fermata, free
  time). The rhythm there is a best guess.
- `missing?` already ignores overtones of struck notes and the keys next to them. On the Bach test it
  left 2 faint false alarms (13–14 dB rise). Treat flags under ~15 dB rise as low priority.

It also writes listening files: `compare.wav` (left ear = recording, right ear = the score played
back; differences are easy to hear on headphones), `score_audio.wav`, and `bar_NNN.wav` for each
flagged bar (the recording, a pause, then the score).

## 7. Fix, rebuild, re-verify (loop until clean)

For each flagged bar, look at the evidence before changing anything:
```bash
$P $K/notes_at.py <t0> <t1> consensus.mid transkun.mid bytedance.mid score.musicxml.timed.mid
```
Then fix it in piece.json, never by hand-editing output:
- a real missed or extra note → `"edits": {"add": [[start_s, end_s, "G4"]], "remove": [[time_s, "F#4"]]}`
  (times from the report. Add a note only when the spectrum flag, the musical context, and at least
  one model or the bar's harmony agree. When unsure, leave it for the user's listening check).
- a wrong hand split in a passage → `"hand_split": {"23-24": "C4"}` (notes from C4 up go to RH).
  Per beat: `{"58.2": "E4", "58.3": "C4"}` (bar 58 from beat 2, then from beat 3). Read every bar
  as a pianist would: a hand holding a chord while reaching under it, or a 16th run split mid-figure
  (LH D3 A3 D4 E4 | RH F#4 G#4 A4) means the split is wrong.
- a wrong chord symbol → `"chord_names": {"61.3": "E7sus4"}`; `""` removes one. Check each symbol
  against the notes sounding (score_bars.py); detected symbols can run a half bar early or late.
  Off-beat keys work too: `"4.1.5": "A#dim"` (bar 4, beat 1½: a passing chord on a chromatic bass walk).
- triplet vs straight wrong → `"triplets": "off"` or `"all"`. Wrong meter → `"meter"`.
- wrong key → `"keys"`.
- **held stanza endings** (hymns especially): the performer holds the last note of a stanza 2 beats
  longer than written, so the next stanza starts on beat 3. Line up a landmark (the verse's first
  downbeat, a refrain cadence) across stanzas, in beats. Each 2-beat slip is a 2/4 bar there:
  `"bar_beats": {"22": 2}` (printed with the meter changes; the bar holds the tied note + pickup).
  `"start_shift": 2` moves bar 1 two beats later when the intro itself starts mid-bar. A ritardando
  the tracker counted as one beat too many: `"beat_counts": {"307.56": 1}` (tracker interval start → beats).
  A passage where the tracker locked onto a dotted lilt (stray triplets/16ths): `"downbeats_set"`.
  Tested Dec 2026 on "Draw Me Nearer" (Selah): 4 two-beat holds plus 1 ritardando; every stanza then
  started on beat 1.
- a quick ornament printed as a chord (a crushed note or turn 0.1 s before its main note, short):
  `"edits": {"remove": [[407.75, "D4"], [407.87, "C4"]]}` plus `"grace_notes": {"91.1": ["D4", "C4"]}`
  (one note: slashed acciaccatura; several: 16th graces). verify.py then lists them as "dropped".
  Find them by comparing each notated chord's played onsets: a short note well ahead of the rest.
  Off-beat keys work too: `"5.4.5": ["G4"]` (bar 5, beat 4½). Joy to the World (Selah, Dec 2026) had
  First rule out a wrong beat unit: in Joy to the World 17 such "lead-ins" turned out to be the tune's
  own 16ths once the score was rebuilt on the real quarter beat (see the beat-unit check). Only a note
  far shorter than a 16th at the real tempo is a grace note. A sweep whose notes the pedal holds is
  still a grace group.
  Check `remove` hits the right note: it takes every same-pitch note within 0.08 s.
- bar lines on the wrong beats (the tune's strong notes land on beat 3, or chords change mid-bar):
  the tracker's downbeats were off. Check bars of unusual length in `bar_times`. Only set
  `"irregular_bars": true` if the music really changes bar length. To find a drift, list every
  bass chord's beat position (they belong on 1 and 3): Amazing Grace's slow final verse had every
  chord on beat 4, tied over the bar, for 10 bars. Fix with `"downbeats_set": [t1, t2, ...]` (the
  real downbeats in seconds, read from the chord changes and the tune's form: a hymn verse is 16
  bars). One beat the tracker missed under a held note: `"beats_add": [224.90]`. Check the bar count
  afterwards: adding a lone beat can shift every later bar line.
- Piece.json keys use the build's bar numbers (a pickup is bar 1). With a pickup the printed score
  numbers it bar 0, so printed numbers are one less: convert when telling the user.
To read the notation of any bar as text (beat, pitches, length, ties): `$P $K/score_bars.py score.musicxml 12,13`.
Rebuild (step 4), re-run verify. Target before engraving: notation matches the verified notes ≥ 99.5%,
0 dropped / 0 added, every remaining flagged bar either fixed or noted as "check by ear" with a reason.
Weak and missing flags on a reverberant or noisy recording are partly false alarms. Judge them with
notes_at.py and the harmony; don't add notes just to clear the report.

## 8. Engrave and proofread every page (required)

```bash
cat > print.json <<'EOF'
{"title": "The Song", "subtitle": "Traditional English Carol", "credit_left": "Piano Solo",
 "credit_right": "As performed by <Performer>", "credit_right_short": "<Performer>",
 "footer": "Transcribed from the recording “<video title>” by <Performer>", "paper": "letter"}
EOF
$P $K/engrave.py score.musicxml score.pdf print.json
$P $K/proof_pages.py score.pdf proof/
```
Verovio (Leipzig font) → SVG → HTML with a title block, running heads and page footers → headless
Chrome/Edge `--print-to-pdf` (vector, real fonts). Open each `proof/pageN.png` and check: the melody is
in RH voice 1 and recognisable; bar lines fall on the tune's strong beats; triplet brackets only where
the music swings in threes; key signatures and the key-change bar; section marks; no ledger-line
stacks (clef changes); chord symbols plausible; final barline. Fix in piece.json and rebuild.

Publishing-standard checklist (Gould, *Behind Bars*; publisher house style), all handled by the
scripts but verify on the page: title, then composer/lyricist credits on the right, arranger/performer
under them; tempo mark above the first bar; key signature on every system, time signature only at the
start and at changes; pickup bar short; beams by beat; no nested or unbracketed tuplets; ties instead
of unwritable values; chord symbols above the treble staff on the beat they start; boxed section
marks with a double barline before each; final barline; running heads and page numbers from page 2.

**If the user has the official sheet music** (or any reference edition), compare against it: read
its pages bar by bar against `score_bars.py` output, encode its chord symbols and run
`$P $K/grade_chords.py score.musicxml.json ref_chords.json`, and check that bar 1 and the bar count
match. Every systematic difference is a skill bug to fix in the scripts, not just in this score.

## 9. Deliver

Deliver PDF + MusicXML (editable in MuseScore) + consensus MIDI, **plus the accuracy numbers**: model
agreement, notation match %, bars checked, and the short list of bars still marked "check by ear"
with their times, and `compare.wav` / the bar clips so the user can confirm them. Don't claim 100%:
say what was verified and what is left to the user's ear.

## Touch-ups: "richer chords" and other edits to the arrangement

**One command** (use this by default; "make a version", "richer chords", "add an intro"):
```bash
$P $K/make_version.py <transcription dir> --out <new dir> [--chords rich|subtle|none] [--no-intro] [--no-tag]
```
It copies what it needs (the transcription is not changed), runs enrich → build → prune until every
hand is playable, inserts a 4-bar intro and a 2-bar tag transposed to the piece's key, engraves with an
"arrangement with …" subtitle and a "for personal use" footer, writes proof pages and playback.wav,
and prints a check (bar count, overfull bars, hard stretches; exit 1 on a problem). It skips the intro
when the piece already has one, and the tag when the last bar isn't a struck final chord. It also skips
both for minor keys and meters other than 4/4, and says so. Then read every proof page, and send the
PDF and playback.wav. Tested on: the Merry Little Christmas ballad (A♭, full intro + tag), Jingle Bells
(stride, own intro, tied ending: both skipped), the Bach prelude (C, tied ending), and a minor 3/4 case.

The manual steps below are what it runs, for custom changes.

When the user asks to change the music itself (not fix the transcription), work in a copy of the
folder so the faithful transcription stays as it is. Title the edition (subtitle "… · richer-chords
edition") and change the footer to "… based on the recording by <performer> · for personal use".
- **Richer chords** (same melody, rhythm and bass; colour tones inside the existing voicings):
  ```bash
  $P $K/enrich_chords.py consensus.mid score.musicxml.json piece.json          # --level 1 = subtler
  $P $K/build_score.py consensus.mid beats.npz score.musicxml piece.json
  $P $K/enrich_chords.py consensus.mid score.musicxml.json piece.json --prune score.musicxml.timed.mid
  ```
  Repeat enrich → build → prune until it prunes 0. Prune removes any added note that leaves a hand
  with more than 5 notes or a stretch wider than a 10th, and the next run retries it in another
  octave. maj7→Maj9, m7→m9/m11, 7→9/13 (7♭9 when it resolves to minor), m7♭5→m11♭5. Chord symbols
  are renamed to match what stayed. The first run saves the transcribed harmony in piece.json
  (`enrich_base_chords`). Correct a misread chord there before enriching (and with the user's
  reference edition, use its chords). `chord_names_manual` {"bar.beat": "F7#9"} overrides any name.
- **Other changes** (fills, a different ending, simpler or fuller voicings): `"edits"` add/remove in
  piece.json, plus `"chord_names"` for symbols. Keep hands playable (check with score_bars.py).
- **Intro / tag / interlude**: write the new bars in a bars.json and insert them into the built
  score: `$P $K/insert_bars.py score.musicxml bars.json score_v2.musicxml` (format in the script's
  docstring). Then engrave score_v2.musicxml. Good intros quote the tune's opening motif over a ii–V
  turnaround into the first chord. A good tag repeats the last cadence (iii–VI–ii–V) before the final
  chord. Keep each hand within a 10th and ≤5 notes, and use ♭9/9/13 voicings that match the edition.
  `$P $K/play_score.py score_v2.musicxml out.wav --bpm 62` plays it at a steady tempo.
- Always proofread the pages and send the playback (`verify.py dl/audio.wav score.musicxml.timed.mid
  score.musicxml --out review` writes `review/score_audio.wav`) so the user hears it before playing.

## Credits and rights

Credit the composer when the song isn't traditional (e.g. "Music by Hugh Martin and Ralph Blane"),
and the performer/arranger honestly ("As performed by …", "Transcribed from the recording …").
Do not add a copyright notice, logo or "Published by" in their name, and don't present it as their
official edition. If the user wants to publish or sell it, tell them the arrangement is likely
copyrighted by the arranger even when the tune is public domain, so they need permission.

## Known limits (tell the user)

Free-time intros are approximate (`rhythm?` bars). Altered dominants (7♭9/♯9/♭13) are named by
their nearest plain chord, sometimes a wrong one (F7 with A♭ read as Fm7♭5). Bass anticipations
written tied across the bar in jazz editions are notated on the beat. Inner notes can reasonably go to either hand:
broken-chord LH patterns whose top reaches above middle C sometimes land in the RH (fix with
`hand_split`). Pedal marks, dynamics and ritardandos are not notated. Mixed meters and tuplets other
than triplets (quintuplets, etc.) are not supported. verify.py's thresholds were tuned on synthetic
tests, so on a real recording treat `missing?`/`weak?` as leads to check, not verdicts.
