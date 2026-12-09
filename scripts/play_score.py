"""Play a MusicXML score at a steady tempo (simple synthesized piano) so arrangement changes can be heard.
Usage: python play_score.py score.musicxml out.wav [--bpm 65] [--mid out.mid]
Tempo is per quarter note; ties are joined. No rubato or pedal, so it is plainer than a real performance.
"""
import argparse, numpy as np, soundfile as sf, pretty_midi
from music21 import converter

ap = argparse.ArgumentParser(); ap.add_argument("xml"); ap.add_argument("wav")
ap.add_argument("--bpm", type=float, default=72); ap.add_argument("--mid")
a = ap.parse_args()
s = converter.parse(a.xml).stripTies()
spq = 60.0 / a.bpm
notes = []
for part in s.parts:
    for n in part.flatten().notes:
        if type(n).__name__ == "ChordSymbol": continue
        t0 = float(n.getOffsetInHierarchy(part)) * spq; d = float(n.quarterLength) * spq
        for p in n.pitches: notes.append((t0, t0 + max(d, 0.08), p.midi))
sr = 22050
end = max(e for _, e, _ in notes) + 3
out = np.zeros(int(end * sr), dtype=np.float32)
for t0, t1, p in notes:
    f0 = 440 * 2 ** ((p - 69) / 12); dur = t1 - t0
    L = int((dur + 0.4) * sr); t = np.arange(L) / sr
    tau = float(np.clip(2.5 * 2 ** (-(p - 60) / 18), 0.25, 5))
    env = np.minimum(t / 0.004, 1) * np.exp(-t / tau) * np.clip(1 - (t - dur) / 0.4, 0, 1)
    wave = sum(np.sin(2 * np.pi * f0 * h * t) / h ** 1.6 for h in range(1, 7) if f0 * h < sr / 2)
    s0 = int(t0 * sr); seg = out[s0:s0 + L]; seg += (0.1 * wave * env)[:len(seg)]
out /= max(np.abs(out).max(), 1e-9) / 0.9
sf.write(a.wav, out, sr)
if a.mid:
    pm = pretty_midi.PrettyMIDI(); inst = pretty_midi.Instrument(0)
    inst.notes = [pretty_midi.Note(80, p, t0, t1) for t0, t1, p in notes]; pm.instruments.append(inst); pm.write(a.mid)
print(f"{len(notes)} notes, {end - 3:.0f} s, wrote {a.wav}")
