"""Cross-check two transcriptions against the recording and write the consensus MIDI.
Usage: python consensus.py <audio.wav> <transkun.mid> <bytedance.mid> <out.mid>
Keeps notes both models found, plus single-model notes whose onset is confirmed in the CQT
(rise and level at least the 5th percentile of the agreed notes). A single-model note shorter than
30 ms is dropped: ByteDance sometimes emits 10 ms "notes" for an overtone of a loud note."""
import sys, numpy as np, librosa, pretty_midi
from collections import defaultdict
audio, mA, mB = sys.argv[1:4]
y, sr = librosa.load(audio, sr=22050)
hop = 256
C = np.abs(librosa.cqt(y, sr=sr, hop_length=hop, fmin=librosa.note_to_hz('A0'), n_bins=88*3, bins_per_octave=36))
C = librosa.amplitude_to_db(C, ref=np.max)
C = C.reshape(88, 3, -1).max(axis=1)            # one row per piano key
def score(n):
    k = n.pitch - 21; f = int(n.start * sr / hop)
    pre = C[k, max(0, f - 6):max(1, f - 1)].mean()
    post = C[k, f:f + 6].max()
    return post - pre, post
A = [n for i in pretty_midi.PrettyMIDI(mA).instruments for n in i.notes]
B = [n for i in pretty_midi.PrettyMIDI(mB).instruments for n in i.notes]
def idx(ns):
    d = defaultdict(list)
    for n in ns: d[n.pitch].append(n.start)
    return {k: np.array(v) for k, v in d.items()}
iA, iB = idx(A), idx(B)
has = lambda d, n: n.pitch in d and np.min(np.abs(d[n.pitch] - n.start)) < 0.05
agree = [n for n in A if has(iB, n)]; onlyA = [n for n in A if not has(iB, n)]; onlyB = [n for n in B if not has(iA, n)]
sa = np.array([score(n) for n in agree])
print(f"agreed {len(agree)}: onset rise median {np.median(sa[:,0]):.1f} dB, 10th pct {np.percentile(sa[:,0],10):.1f}; level median {np.median(sa[:,1]):.1f} dB")
thr_rise, thr_lvl = np.percentile(sa[:,0], 5), np.percentile(sa[:,1], 5)
MIN_D = 0.03
for name, ns in (("Transkun-only", onlyA), ("ByteDance-only", onlyB)):
    s = np.array([score(n) for n in ns]) if ns else np.zeros((0, 2))
    ok = [(n, r, l) for n, (r, l) in zip(ns, s) if r >= thr_rise and l >= thr_lvl and n.end - n.start >= MIN_D]
    print(f"{name}: {len(ns)} notes, {len(ok)} pass the spectral check")
    for n, r, l in ok[:12]: print(f"   {n.start:7.2f}s {pretty_midi.note_number_to_name(n.pitch):4s} vel {n.velocity} rise {r:.1f} level {l:.1f}")
# write consensus: agreed + single-model notes confirmed by the spectrum
def held_by(other, n):
    """the other model holds this same key straight through this onset: a re-strike is doubtful"""
    return any(m.pitch == n.pitch and m.start < n.start - 0.1 and m.end > n.start + 0.1 for m in other)
r_med = np.median(sa[:, 0])
def ok_(n, r, l, other):
    if n.end - n.start < MIN_D or r < thr_rise or l < thr_lvl: return False
    # a soft single-model re-strike inside a note the other model holds is usually the held note's
    # swell (pedal, sympathetic resonance): it needs a typical attack, not just a detectable one
    # Only Transkun's holds count: ByteDance's note lengths include the sustain pedal.
    return r >= r_med if other is A and held_by(other, n) else True
keep = agree + [n for n, (r, l) in zip(onlyA, [score(n) for n in onlyA]) if ok_(n, r, l, B)] \
             + [n for n, (r, l) in zip(onlyB, [score(n) for n in onlyB]) if ok_(n, r, l, A)]
print("single-model re-strikes of a key the other model holds, dropped:",
      sum(1 for ns, o in ((onlyA, B), (onlyB, A)) for n in ns
          if o is A and held_by(o, n) and not ok_(n, *score(n), o) and score(n)[0] >= thr_rise))
pm = pretty_midi.PrettyMIDI(); inst = pretty_midi.Instrument(0, name="Piano")
inst.notes = sorted([pretty_midi.Note(n.velocity, n.pitch, n.start, n.end) for n in keep], key=lambda n: n.start)
pm.instruments.append(inst); pm.write(sys.argv[4]); print("consensus notes:", len(inst.notes))
