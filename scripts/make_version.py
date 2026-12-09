"""Make an arranged version of a finished transcription in one command: richer chords, a composed
intro and a tag ending, engraved, proofread pages, playability check and a playback file.

Usage:
  python -I make_version.py <transcription dir> --out <new dir> [--chords rich|subtle|none]
                            [--no-intro] [--no-tag] [--subtitle "..."] [--bpm 62]
The transcription dir is the output of transcribe.py (consensus.mid, beats.npz, piece.json,
print.json, score.musicxml.json). It is not changed. Writes in --out: score.musicxml, score.pdf,
proof/pageN.png, playback.wav, and prints a check summary (exit code 1 if a check fails).

Intro (4 bars) and tag (2 bars before the last bar) are 4/4 templates in the piece's major key:
IVmaj9 | iiim9 VI7b9 | iim9 V9 | Vsus4 V7b9 (top line quotes 3-1-3-5 of the key), and
iiim9 VI7b9 | iim9 V7b9 before the final chord. Skipped with a note: other meters, minor keys, an intro when the piece already has one, and a
tag when the last bar is not a struck final chord (tied into, or starts with a rest).
"""
import sys, os, json, shutil, subprocess, argparse
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable
ap = argparse.ArgumentParser()
ap.add_argument("src"); ap.add_argument("--out", required=True)
ap.add_argument("--chords", choices=["rich", "subtle", "none"], default="rich")
ap.add_argument("--no-intro", action="store_true"); ap.add_argument("--no-tag", action="store_true")
ap.add_argument("--subtitle"); ap.add_argument("--bpm", type=float)
a = ap.parse_args()
src, out = Path(a.src).resolve(), Path(a.out).resolve()
need = ["consensus.mid", "beats.npz", "piece.json", "score.musicxml.json"]
miss = [f for f in need if not (src / f).exists()]
if miss: sys.exit(f"{src} is missing {miss}: run transcribe.py there first")
if out == src: sys.exit("--out must be a new folder (the transcription stays as it is)")
out.mkdir(parents=True, exist_ok=True)
for f in need + ["print.json"]:
    if (src / f).exists(): shutil.copy2(src / f, out / f)
os.chdir(out)
env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
problems = []

def run(args, label):
    r = subprocess.run([PY, "-I"] + [str(x) for x in args], env=env, text=True, capture_output=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        sys.exit(f"{label} failed:\n" + "\n".join((r.stdout + r.stderr).splitlines()[-20:]))
    return r.stdout

# ---------------------------------------------------------------- 1. chords: enrich -> build -> prune until playable
build = [HERE / "build_score.py", "consensus.mid", "beats.npz", "score.musicxml", "piece.json"]
cfg = json.load(open("piece.json", encoding="utf-8"))
if a.chords == "none":
    run(build, "build")
else:
    lvl = "2" if a.chords == "rich" else "1"
    # start from the transcription's own harmony and notes: drop the adds of any earlier enrich run
    for k in ("enrich_skip",): cfg.pop(k, None)
    json.dump(cfg, open("piece.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    for it in range(6):
        msg = run([HERE / "enrich_chords.py", "consensus.mid", "score.musicxml.json", "piece.json", "--level", lvl],
                  "enrich").splitlines()[0]
        run(build, "build")
        pr = run([HERE / "enrich_chords.py", "consensus.mid", "score.musicxml.json", "piece.json",
                  "--prune", "score.musicxml.timed.mid"], "prune").strip()
        if pr.startswith("pruned 0 "): break
    else:
        run(build, "build"); problems.append("enrich did not settle after 6 rounds")
    print("chords:", msg)

info = json.load(open("score.musicxml.json", encoding="utf-8"))

# ---------------------------------------------------------------- 2. intro / tag
from music21 import pitch, interval, harmony, converter

TEMPLATE_KEY = "A-"
def deg(root, qual): return (root, qual)
INTRO = [
    {"chords": [[1, "D-", "Maj9"]],
     "rh": [[1, 1.5, "F4 A-4 C5"], [2.5, 0.25, "A-4"], [2.75, 0.25, "C5"], [3, 1.5, "F4 A-4 E-5"], [4.5, 0.5, "F5"]],
     "lh": [[1, 2, "D-2 A-2 C3"], [3, 2, "D-2 A-2 F3"]]},
    {"chords": [[1, "C", "m9"], [3, "F", "7b9"]],
     "rh": [[1, 1.5, "E-4 G4 B-4 D5"], [2.5, 0.5, "C5"], [3, 1.5, "E-4 G-4 A4 E-5"], [4.5, 0.5, "D-5"]],
     "lh": [[1, 2, "C2 G2 B-2"], [3, 2, "F2 E-3"]]},
    {"chords": [[1, "B-", "m9"], [3, "E-", "9"]],
     "rh": [[1, 1.5, "D-4 F4 A-4 C5"], [2.5, 0.5, "B-4"], [3, 1.5, "G4 D-5 F5"], [4.5, 0.5, "E-5"]],
     "lh": [[1, 2, "B-2 F3 A-3"], [3, 2, "E-2 D-3"]]},
    {"chords": [[1, "E-", "sus4"], [3, "E-", "7b9"]],
     "rh": [[1, 2, "A-4 D-5 F5"], [3, 1, "G4 D-5 E5"], [4, 1, "G4 D-5 F-5"]],
     "lh": [[1, 2, "E-2 D-3"], [3, 2, "E-2 D-3"]]}]
TAG = [
    {"chords": [[1, "C", "m9"], [3, "F", "7b9"]],
     "rh": [[1, 1.5, "E-4 G4 B-4 D5"], [2.5, 0.5, "C5"], [3, 1.5, "E-4 G-4 A4 E-5"], [4.5, 0.5, "D-5"]],
     "lh": [[1, 2, "C2 G2 B-2"], [3, 2, "F2 E-3"]]},
    {"chords": [[1, "B-", "m9"], [3, "E-", "7b9"]],
     "rh": [[1, 1.5, "D-4 F4 A-4 C5"], [2.5, 0.5, "B-4"], [3, 2, "G4 D-5 F-5"]],
     "lh": [[1, 2, "B-2 F3 A-3"], [3, 2, "E-2 D-3"]]}]

def transpose(bars, iv):
    res = []
    for b in bars:
        t = lambda ps: " ".join(pitch.Pitch(p).transpose(iv).nameWithOctave for p in ps.split())
        res.append({"chords": [[bt, pitch.Pitch(r).transpose(iv).name + q] for bt, r, q in b["chords"]],
                    "rh": [[x, d, t(ps)] for x, d, ps in b["rh"]], "lh": [[x, d, t(ps)] for x, d, ps in b["lh"]]})
    return res

def key_iv(kname):
    """interval from the template key to kname, chosen to move the least (keeps the register)"""
    up = interval.Interval(pitch.Pitch(TEMPLATE_KEY + "4"), pitch.Pitch(kname + "4"))
    if up.semitones > 6: up = interval.Interval(pitch.Pitch(TEMPLATE_KEY + "4"), pitch.Pitch(kname + "3"))
    if up.semitones < -5: up = interval.Interval(pitch.Pitch(TEMPLATE_KEY + "4"), pitch.Pitch(kname + "5"))
    return up

blocks, notes = [], []
four = info["meter"] == "4/4"
has_intro = any("intro" in str(v).lower() for v in cfg.get("sections", {}).values())

def clean_final_bar():
    """the last bar must start with a struck chord and have nothing tied into it, or a tag can't go before it"""
    sc = converter.parse("score.musicxml"); last = [p.getElementsByClass("Measure")[-1] for p in sc.parts]
    struck = False
    for m in last:
        for n in m.recurse().notes:
            if isinstance(n, harmony.ChordSymbol): continue
            ties = [n.tie] if n.tie else [x.tie for x in getattr(n, "notes", []) if x.tie]
            if any(t and t.type in ("stop", "continue") for t in ties): return False, "the last bar is tied into"
            if float(n.getOffsetInHierarchy(m)) == 0: struck = True
    return (True, "") if struck else (False, "the last bar doesn't start with a chord")
k_first, k_last = info["keys"][0][1], info["keys"][-1][1]
for want, name, tmpl, kk, before, extra in (
        (not a.no_intro, "intro", INTRO, k_first, 1, {"label": "Intro", "double_bar": True}),
        (not a.no_tag, "tag", TAG, k_last, info["bars"], {"double_bar": False})):
    if not want: continue
    if not four: notes.append(f"{name} skipped: the template is 4/4 and this piece is {info['meter']}"); continue
    if name == "intro" and has_intro: notes.append("intro skipped: the piece already has an intro"); continue
    if name == "tag":
        ok, why = clean_final_bar()
        if not ok: notes.append(f"tag skipped: {why}, so the ending is kept as played"); continue
    if kk[0].islower(): notes.append(f"{name} skipped: the template is for major keys and this is in {kk} minor"); continue
    if name == "intro" and (info.get("tempo_bpm") or 0) > 100: extra = {**extra, "text": "Freely"}
    blocks.append({"before": before, "bars": transpose(tmpl, key_iv(kk)), **extra})
final = "score.musicxml"
if blocks:
    json.dump(blocks, open("bars.json", "w", encoding="utf-8"), indent=1)
    run([HERE / "insert_bars.py", "score.musicxml", "bars.json", "score_version.musicxml"], "insert intro/tag")
    final = "score_version.musicxml"

# ---------------------------------------------------------------- 3. print, engrave, proof, playback
pj = json.load(open("print.json", encoding="utf-8")) if Path("print.json").exists() else {"title": cfg.get("title", "")}
parts = []
if a.chords != "none": parts.append("richer chords" if a.chords == "rich" else "added colour tones")
if blocks: parts.append(" and ".join(b.get("label", "tag").lower() for b in blocks))
perf = pj.get("credit_right_short") or ""
pj["subtitle"] = a.subtitle or ((pj.get("subtitle") + " · " if pj.get("subtitle") else "") +
                                "arrangement with " + ", ".join(parts) if parts else pj.get("subtitle", ""))
pj["footer"] = "Arrangement based on the recording" + (f" by {perf}" if perf else "") + " · for personal use"
json.dump(pj, open("print.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
run([HERE / "engrave.py", final, "score.pdf", "print.json"], "engrave")
shutil.rmtree("proof", ignore_errors=True)
pages = run([HERE / "proof_pages.py", "score.pdf", "proof", "110"], "proof pages").strip().splitlines()[-1]
bpm = a.bpm or info.get("tempo_bpm") or 72
run([HERE / "play_score.py", final, "playback.wav", "--bpm", bpm, "--mid", "playback.mid"], "playback")

# ---------------------------------------------------------------- 4. checks
s = converter.parse(final)
hard = []
for part, nm in zip(s.parts, ("RH", "LH")):
    for m in part.getElementsByClass("Measure"):
        at = {}
        for n in m.recurse().notes:
            if isinstance(n, harmony.ChordSymbol): continue
            o = round(float(n.getOffsetInHierarchy(m)), 3); at.setdefault(o, set()).update(p.midi for p in n.pitches)
        for o, ps in at.items():
            if len(ps) > 5 or max(ps) - min(ps) > 16: hard.append(f"{nm} bar {m.number} beat {o + 1:g}")
        num, den = (int(x) for x in info["meter"].split("/"))
        if m.duration.quarterLength > num * 4 / den + 1e-6:
            problems.append(f"{nm} bar {m.number} is overfull")
n_bars = len(s.parts[0].getElementsByClass("Measure"))
exp = info["bars"] + sum(len(b["bars"]) for b in blocks)
if n_bars != exp: problems.append(f"bar count {n_bars}, expected {exp}")
print(f"\n== version  ({out})")
print(f"{n_bars} bars ({info['bars']} transcribed + {exp - info['bars']} new), {pages}")
print("subtitle:", pj["subtitle"])
for x in notes: print("note:", x)
print("hard stretches (more than 5 notes or a 10th in one hand):", ", ".join(hard) if hard else "none")
if hard: print("  (compare with the transcription: stretches already there are the performer's own voicings)")
for x in problems: print("PROBLEM:", x)
print("\nfiles: score.pdf, " + final + ", playback.wav, proof/page*.png (read every page before delivering)")
sys.exit(1 if problems else 0)
