"""One command from a YouTube link (or an audio file) to a checked, engraved score.

Usage:
  python -I transcribe.py <youtube-url | audio file> [--out DIR] [--rebuild] [--force]

Runs every automatic step of the skill, in order, skipping steps whose outputs already exist:
  1. download the audio + video info (title, uploader, description)            dl/audio.wav, dl/info.json
  2. Transkun, ByteDance and the beat tracker, in parallel                     transkun.mid bytedance.mid beats.npz
  3. consensus of the two models, checked against the spectrum                 consensus.mid
  4. score (writes piece.json / print.json first if missing)                    score.musicxml (+ .json, .timed.mid)
  5. bar-by-bar check against the recording                                     review/report.md, compare.wav
  6. engraving and page images for proofreading                                 score.pdf, proof/pageN.png
--rebuild  redo 4-6 only (after editing piece.json / print.json)
--force    redo everything
What it can't do (Claude does it after): label sections, fix flagged bars, proofread the pages.
"""
import sys, os, json, re, subprocess, argparse, shutil, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable
BIN = Path(PY).parent
CKPT = Path.home() / ".piano-transcription" / "bytedance_note_F1=0.9677_pedal_F1=0.9186.pth"

ap = argparse.ArgumentParser()
ap.add_argument("source"); ap.add_argument("--out"); ap.add_argument("--rebuild", action="store_true")
ap.add_argument("--force", action="store_true")
a = ap.parse_args()
is_url = re.match(r"https?://", a.source) is not None
out = Path(a.out or ("transcription-" + time.strftime("%Y%m%d-%H%M%S"))).resolve()
(out / "dl").mkdir(parents=True, exist_ok=True)
os.chdir(out)
env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")

def exe(name):
    for c in (BIN / (name + ".exe"), BIN / name):
        if c.exists(): return str(c)
    w = shutil.which(name)
    if w: return w
    sys.exit(f"{name} not found: run setup.ps1 first")

def run(cmd, label, check=True):
    print(f"\n== {label}", flush=True)
    r = subprocess.run(cmd, env=env, text=True, capture_output=True, encoding="utf-8", errors="replace")
    keep = [l for l in (r.stdout + r.stderr).splitlines() if l.strip() and "warn" not in l.lower()]
    print("\n".join(keep[-25:]), flush=True)
    if check and r.returncode != 0: sys.exit(f"{label} failed (exit {r.returncode})")
    return r.stdout

def need(*files):
    return a.force or not all(Path(f).exists() and Path(f).stat().st_size > 0 for f in files)

# ---------------------------------------------------------------- 1. audio + info
if need("dl/audio.wav"):
    if is_url:
        import imageio_ffmpeg
        ff = imageio_ffmpeg.get_ffmpeg_exe()
        info = run([exe("yt-dlp"), "--js-runtimes", "node", "--no-playlist", "--skip-download", "-J", a.source],
                   "video info")
        try:
            j = json.loads(info[info.index("{"):])
            json.dump({k: j.get(k) for k in ("title", "uploader", "channel", "duration", "upload_date", "webpage_url",
                                              "description")}, open("dl/info.json", "w", encoding="utf-8"), indent=1)
        except Exception as ex:
            print("could not read video info:", ex)
        run([exe("yt-dlp"), "--js-runtimes", "node", "--no-playlist", "-f", "bestaudio", "-x", "--audio-format", "wav",
             "--ffmpeg-location", ff, "-o", "dl/audio.%(ext)s", a.source], "download audio")
    else:
        import librosa, soundfile
        y, sr = librosa.load(a.source, sr=None, mono=False)
        soundfile.write("dl/audio.wav", y.T if y.ndim > 1 else y, sr)
        json.dump({"title": Path(a.source).stem, "uploader": ""}, open("dl/info.json", "w", encoding="utf-8"))
info = json.load(open("dl/info.json", encoding="utf-8")) if Path("dl/info.json").exists() else {}
vt, who = info.get("title") or "Untitled", info.get("uploader") or info.get("channel") or ""
print(f"\nrecording: {vt} | {who} | {info.get('duration')} s")
desc = (info.get("description") or "").lower()
if any(w in desc for w in ("sheet music", "sheets", "musicnotes", "pdf", "score")):
    print("NOTE: the description mentions sheet music: the performer may sell the official arrangement.")

# ---------------------------------------------------------------- 2. models + beats in parallel
jobs = []
if need("transkun.mid"):
    jobs.append(("Transkun", subprocess.Popen([exe("transkun"), "dl/audio.wav", "transkun.mid"], env=env,
                                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")))
if need("bytedance.mid"):
    jobs.append(("ByteDance", subprocess.Popen([PY, "-I", str(HERE / "transcribe_bytedance.py"), "dl/audio.wav",
                                                "bytedance.mid", str(CKPT)], env=env,
                                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")))
if need("beats.npz"):
    jobs.append(("beats", subprocess.Popen([PY, "-I", str(HERE / "beats.py"), "dl/audio.wav", "beats.npz"], env=env,
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")))
if jobs: print(f"\n== running {', '.join(n for n, _ in jobs)} in parallel (a few minutes per minute of audio on CPU)", flush=True)
for name, p in jobs:
    o, _ = p.communicate()
    lines = [l for l in o.splitlines() if l.strip() and "warn" not in l.lower()]
    print(f"-- {name}: " + (lines[-1] if lines else "done"), flush=True)
    if p.returncode != 0: sys.exit(f"{name} failed:\n" + "\n".join(lines[-15:]))
beat_line = ""
if Path("beats.npz").exists():
    beat_line = run([PY, "-I", "-c", "import numpy as np; b=np.load('beats.npz'); B,D=b['beats'],b['downbeats'];"
                     "per=[int(((B>=x)&(B<y)).sum()) for x,y in zip(D[:-1],D[1:])];"
                     "print(f'~{60/np.median(np.diff(B)):.0f} bpm, beats per bar', {k:per.count(k) for k in set(per)})"],
                    "beats", check=False)

# ---------------------------------------------------------------- 3. consensus
if need("consensus.mid"):
    run([PY, "-I", str(HERE / "consensus.py"), "dl/audio.wav", "transkun.mid", "bytedance.mid", "consensus.mid"], "consensus")

# ---------------------------------------------------------------- 4-6. score, check, engrave
def clean_title(t):
    t = re.split(r"\s+[-|–—]\s+|\s*\(|\s*\[|\s*\|", t)[0]
    t = re.sub(r"(?i)\b(piano (solo|cover|version|tutorial)|sheet music|tutorial|cover)\b", "", t).strip(" -|")
    return t or "Untitled"
if not Path("piece.json").exists():
    json.dump({"title": clean_title(vt)}, open("piece.json", "w", encoding="utf-8"), indent=1)
    print("wrote piece.json (edit meter / sections / fixes here, then --rebuild)")
if not Path("print.json").exists():
    title = json.load(open("piece.json", encoding="utf-8"))["title"]
    json.dump({"title": title, "subtitle": "", "credit_left": "Piano Solo",
               "credit_right": f"As performed by {who}" if who else "", "credit_right_short": who,
               "footer": f"Transcribed from the recording “{vt}”" + (f" by {who}" if who else ""),
               "paper": "letter"}, open("print.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("wrote print.json (add the composer to credit_right, e.g. \"Music by X\\nAs performed by Y\")")
if a.rebuild or a.force or need("score.musicxml"):
    run([PY, "-I", str(HERE / "build_score.py"), "consensus.mid", "beats.npz", "score.musicxml", "piece.json"], "score")
    run([PY, "-I", str(HERE / "melody_map.py"), "score.musicxml"], "melody map (for section labels)", check=False)
if a.rebuild or a.force or need("review/report.md"):
    shutil.rmtree("review", ignore_errors=True)
    run([PY, "-I", str(HERE / "verify.py"), "dl/audio.wav", "consensus.mid", "score.musicxml",
         "--models", "transkun.mid", "bytedance.mid", "--out", "review"], "check against the recording")
if a.rebuild or a.force or need("score.pdf"):
    run([PY, "-I", str(HERE / "engrave.py"), "score.musicxml", "score.pdf", "print.json"], "engrave")
    shutil.rmtree("proof", ignore_errors=True)
    run([PY, "-I", str(HERE / "proof_pages.py"), "score.pdf", "proof", "110"], "proof pages")

# ---------------------------------------------------------------- summary
info2 = json.load(open("score.musicxml.json", encoding="utf-8"))
bt = info2["bar_times"]; L = [y - x for x, y in zip(bt[:-1], bt[1:])]
med = sorted(L)[len(L) // 2]
odd = [i + 1 for i, x in enumerate(L) if abs(x - med) > 0.3 * med]
print(f"\n== summary  ({out})")
print(f"meter {info2['meter']}, {info2['bars']} bars, keys {info2['keys']}, ~{info2['tempo_bpm']} bpm")
if odd: print(f"bars of unusual length (check the bar lines there): {odd}")
for l in open("review/report.md", encoding="utf-8"):
    if l.startswith("- ") and "listen:" not in l: print(l.rstrip())
    if l.startswith("## Bars"): break
print("next: label sections in piece.json, fix flagged bars, --rebuild, proofread proof/page*.png")
