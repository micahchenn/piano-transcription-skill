"""Where is the score most likely wrong?  Compares the notated score with the recording, bar by bar.

Usage: python verify.py <audio.wav> <consensus.mid> <score.musicxml> [--models A.mid B.mid] [--out review] [--top 15]
Needs <score.musicxml>.json and <score.musicxml>.timed.mid from build_score.py.

Checks (each flag names a time in seconds + pitch, so a fix can go straight into piece.json "edits"):
  dropped   a verified note that did not make it into the notation (merged repeat, lost in quantizing)
  added     a notated note with no verified note behind it
  moved     notated rhythm more than 1/5 beat away from where the note was played
  missing?  a strong piano onset in the spectrum that no note (or harmonic of a note) explains
  weak?     a kept note with very little spectral evidence (possible ghost note)
  models    the transcription models disagree here (only with --models)
  rhythm?   the beat tracker skipped/merged beats here (fermata, free time): rhythm is a best guess
Writes <out>/report.md, <out>/compare.wav (left ear = recording, right ear = the score played back),
<out>/score_audio.wav, and <out>/bar_NNN.wav for the worst bars (recording, pause, score).
"""
import sys, os, json, bisect, argparse
import numpy as np, librosa, soundfile as sf, pretty_midi
from collections import defaultdict

ap = argparse.ArgumentParser()
ap.add_argument("audio"); ap.add_argument("consensus"); ap.add_argument("score")
ap.add_argument("--models", nargs=2); ap.add_argument("--out", default="review"); ap.add_argument("--top", type=int, default=15)
a = ap.parse_args()
os.makedirs(a.out, exist_ok=True)
info = json.load(open(a.score + ".json"))
BT = info["bar_times"]; BPB = info["beats_per_bar"]; NBAR = info["bars"]
_BS = info.get("bar_starts") or [i * BPB for i in range(NBAR + 1)]
def _blen(b): return (_BS[b] - _BS[b - 1]) if b < len(_BS) else BPB   # beats in bar b (1-based)
name = pretty_midi.note_number_to_name

def bar_of(t): return min(max(bisect.bisect_right(BT, t), 1), NBAR)
def beat_len(t):
    b = bar_of(t); return max((BT[b] - BT[b - 1]) / _blen(b), 0.15)
def beat_pos(t):
    b = bar_of(t); return 1 + (t - BT[b - 1]) / max(BT[b] - BT[b - 1], 1e-6) * _blen(b)
def where(t): return f"bar {bar_of(t)} beat {beat_pos(t):.1f} ({t:.2f}s)"
def notes_of(path):
    return sorted([n for i in pretty_midi.PrettyMIDI(path).instruments for n in i.notes], key=lambda n: (n.start, n.pitch))

cons, timed = notes_of(a.consensus), notes_of(a.score + ".timed.mid")
flags = defaultdict(list)   # bar -> [(weight, text)]
def flag(t, w, text): flags[bar_of(t)].append((w, text))

# ---------------------------------------------------------------- 1. notation vs verified notes
def match(X, Y, tol_beats):
    """greedy same-pitch onset matching; returns pairs and the unmatched of each side"""
    byp = defaultdict(list)
    for j, n in enumerate(Y): byp[n.pitch].append(j)
    used, pairs, lone = set(), [], []
    for n in X:
        tol = tol_beats * beat_len(n.start)
        best = min((abs(Y[j].start - n.start), j) for j in byp[n.pitch] if j not in used) if any(
            j not in used for j in byp[n.pitch]) else (1e9, -1)
        if best[0] <= tol: used.add(best[1]); pairs.append((n, Y[best[1]]))
        else: lone.append(n)
    return pairs, lone, [Y[j] for j in range(len(Y)) if j not in used]
pairs, dropped, added = match(cons, timed, 0.6)
moved = [(c, s) for c, s in pairs if abs(s.start - c.start) / beat_len(c.start) > 0.2]
for n in dropped: flag(n.start, 3, f"dropped  {name(n.pitch)} played at {where(n.start)} is not in the score")
for n in added: flag(n.start, 3, f"added    {name(n.pitch)} notated at {where(n.start)} was not played")
for c, s in moved:
    flag(c.start, 1, f"moved    {name(c.pitch)} played at {where(c.start)}, notated {(s.start - c.start) / beat_len(c.start):+.2f} beat")

# ---------------------------------------------------------------- 2. spectrum: missing and weak notes
y, sr = librosa.load(a.audio, sr=22050); hop = 256
C = np.abs(librosa.cqt(y, sr=sr, hop_length=hop, fmin=librosa.note_to_hz('A0'), n_bins=88 * 3, bins_per_octave=36))
C = librosa.amplitude_to_db(C, ref=np.max).reshape(88, 3, -1).max(axis=1)
T = C.shape[1]
pad = np.pad(C, ((0, 0), (6, 6)), mode="edge")
post = np.max(np.stack([pad[:, 6 + i:6 + i + T] for i in range(6)]), axis=0)
pre = np.mean(np.stack([pad[:, i:i + T] for i in range(1, 6)]), axis=0)
RISE = post - pre
pad2 = np.pad(C, ((0, 0), (0, 20)), mode="edge")
post_long = np.max(np.stack([pad2[:, i:i + T] for i in range(20)]), axis=0)   # low notes swell slowly in the CQT
def ev(n):
    f = min(int(n.start * sr / hop), T - 1); return RISE[n.pitch - 21, f], post[n.pitch - 21, f]
sc = np.array([ev(n) for n in cons if 21 <= n.pitch <= 108])
r_med, l_med = np.median(sc[:, 0]), np.median(sc[:, 1])
r_hi, l_hi = np.percentile(sc[:, 0], 30), np.percentile(sc[:, 1], 30)
# a soft note both models heard is a soft note (quiet chord tones are normal), not a ghost
both = set()
if a.models:
    _A, _B = notes_of(a.models[0]), notes_of(a.models[1])
    _iA = defaultdict(list); _iB = defaultdict(list)
    for n in _A: _iA[n.pitch].append(n.start)
    for n in _B: _iB[n.pitch].append(n.start)
    for n in cons:
        if any(abs(t - n.start) < 0.05 for t in _iA[n.pitch]) and any(abs(t - n.start) < 0.05 for t in _iB[n.pitch]):
            both.add((n.pitch, round(n.start, 3)))
for n, (r, l) in zip([n for n in cons if 21 <= n.pitch <= 108], sc):
    if l < l_med - 15 and (n.pitch, round(n.start, 3)) not in both:
        flag(n.start, 1, f"weak?    {name(n.pitch)} at {where(n.start)} has little spectral evidence")
on_by_t = sorted((n.start, n.pitch) for n in cons)
ts = np.array([t for t, _ in on_by_t])
HARM = (0, 12, 19, 24, 28, 31, 34, 36)
missing = 0; miss_c = []
for k in range(88):
    r = RISE[k]
    cand = np.where((r >= max(r_hi, 0.9 * r_med)) & (post_long[k] >= l_hi))[0]
    last = -99
    for f in cand:
        if f - last < 8 or r[f] < r[max(0, f - 4):f + 5].max(): continue      # one peak per onset
        # the CQT window is long for low notes (Q/f s), so their rise shows up early: look ahead for them
        lead = min(0.5 * 51.4 / librosa.midi_to_hz(k + 21), 0.35)
        last = f; t = f * hop / sr + 0.5 * lead
        i0, i1 = np.searchsorted(ts, t - 0.5 * lead - 0.09), np.searchsorted(ts, t + 0.5 * lead + 0.09)
        near = {p - 21 for _, p in on_by_t[i0:i1]}
        # overtones of a struck note, and the keys either side of them (piano partials are stretched,
        # and the low-frequency CQT bins are wide), explain an attack
        if any(k - h + d in near for h in HARM for d in (-1, 0, 1)): continue
        miss_c.append((t, k, float(r[f])))
# a semitone neighbour at the same moment with a stronger rise is the same event leaking into the next key
for t, k, rr in miss_c:
    if any(abs(t2 - t) < 0.08 and abs(k2 - k) == 1 and r2 > rr for t2, k2, r2 in miss_c): continue
    missing += 1; flag(t, 2, f"missing? {name(k + 21)} struck near {where(t)} (rise {rr:.0f} dB) — no note explains it")

# ---------------------------------------------------------------- 3. model disagreement, tracker doubts
if a.models:
    A, B = notes_of(a.models[0]), notes_of(a.models[1])
    _, onlyA, onlyB = match(A, B, 0.25)
    for n in onlyA + onlyB: flag(n.start, 0.5, f"models   only one model heard {name(n.pitch)} at {where(n.start)}")
    agree = 1 - (len(onlyA) + len(onlyB)) / max(len(A) + len(B), 1)
for b in info.get("uncertain_bars", []):
    flags[b].append((2, "rhythm?  beat tracker skipped or merged beats here (fermata / free time): check the rhythm by ear"))

# ---------------------------------------------------------------- 4. listening files: the score played back
def synth(ns, n_samples):
    out = np.zeros(n_samples + sr * 2, dtype=np.float32)
    for n in ns:
        f0 = 440 * 2 ** ((n.pitch - 69) / 12); dur = max(n.end - n.start, 0.05)
        L = int((dur + 0.25) * sr); t = np.arange(L) / sr
        tau = float(np.clip(2.5 * 2 ** (-(n.pitch - 60) / 18), 0.25, 5))
        env = np.minimum(t / 0.004, 1) * np.exp(-t / tau) * np.clip(1 - (t - dur) / 0.25, 0, 1)
        wave = sum(np.sin(2 * np.pi * f0 * h * t) / h ** 1.6 for h in range(1, 7) if f0 * h < sr / 2)
        s0 = int(n.start * sr); seg = out[s0:s0 + L]; seg += (0.12 * wave * env)[:len(seg)]
    return out[:n_samples]
ys = synth(timed, len(y))
ys *= (np.sqrt(np.mean(y ** 2)) / (np.sqrt(np.mean(ys ** 2)) + 1e-9))
peak = max(np.abs(y).max(), np.abs(ys).max(), 1e-9)
sf.write(os.path.join(a.out, "score_audio.wav"), ys / peak * 0.9, sr)
sf.write(os.path.join(a.out, "compare.wav"), np.stack([y, ys], axis=1) / peak * 0.9, sr)

# ---------------------------------------------------------------- 5. report
total = len(timed)
hard = len(dropped) + len(added)
rank = sorted(flags, key=lambda b: -sum(w for w, _ in flags[b]))
clean = NBAR - len([b for b in flags if sum(w for w, _ in flags[b]) >= 2])
lines = [f"# Transcription check\n",
         f"- notated notes: {total}; verified notes from the models: {len(cons)}",
         f"- notation matches the verified notes: {len(pairs)}/{len(cons)} ({100 * len(pairs) / max(len(cons), 1):.1f}%), "
         f"dropped {len(dropped)}, added {len(added)}, rhythm moved >1/5 beat {len(moved)}",
         f"- unexplained onsets in the spectrum (possible missing notes): {missing}",
         *( [f"- model agreement: {100 * agree:.1f}%"] if a.models else [] ),
         f"- bars with no significant flag: {clean}/{NBAR}\n",
         f"Listen: `compare.wav` (left = recording, right = score) and the bar clips below.\n",
         "## Bars to check, worst first\n"]
for b in rank[:a.top]:
    t0, t1 = BT[b - 1], BT[min(b, NBAR)]
    lines.append(f"### Bar {b}  ({t0:.2f}–{t1:.2f}s, score {sum(w for w, _ in flags[b]):.1f})")
    for w, txt in sorted(flags[b], key=lambda x: -x[0])[:10]: lines.append(f"- {txt}")
    s0, s1 = int(max(t0 - 0.4, 0) * sr), int(min(t1 + 0.4, len(y) / sr) * sr)
    clip = np.concatenate([y[s0:s1], np.zeros(int(0.6 * sr)), ys[s0:s1]]) / peak * 0.9
    sf.write(os.path.join(a.out, f"bar_{b:03d}.wav"), clip, sr); lines.append(f"- listen: `bar_{b:03d}.wav`\n")
open(os.path.join(a.out, "report.md"), "w", encoding="utf-8").write("\n".join(lines))
print("\n".join(lines[:8])); print("worst bars:", rank[:a.top]); print("wrote", os.path.join(a.out, "report.md"))
