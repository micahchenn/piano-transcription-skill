"""Grade a built score against a reference MIDI of the same piece (benchmarking / regression test).
Usage: python grade_reference.py <score.musicxml> <reference.mid>
Reference: a notated MIDI of the piece in 4/4 (e.g. Mutopia). Track names containing "lower" = LH.
Prints exact (bar + 16th position + pitch) accuracy, pitch-per-bar accuracy, hand accuracy, and the worst bars."""
import sys
from fractions import Fraction as F
from collections import Counter, defaultdict
import pretty_midi
from music21 import converter

s = converter.parse(sys.argv[1])
got = {}   # (offset_ql, midi) -> hand
for si, part in enumerate(s.parts):
    for n in part.recurse().notes:
        if "ChordSymbol" in n.classes: continue
        off = F(n.getOffsetInHierarchy(part)).limit_denominator(24)
        for p in n.pitches:
            t = n.tie if not n.isChord else None
            if n.isChord:
                for sub in n.notes:
                    if sub.pitch.midi == p.midi: t = sub.tie or n.tie
            if t is not None and t.type in ("stop", "continue"): continue
            got[(off, p.midi)] = "RH" if si == 0 else "LH"
pm = pretty_midi.PrettyMIDI(sys.argv[2])
truth = {}
for inst in pm.instruments:
    h = "LH" if "lower" in inst.name.lower() else "RH"
    for n in inst.notes: truth[(F(round(pm.time_to_tick(n.start) / pm.resolution * 4), 4), n.pitch)] = h

# the score may start with extra/fewer bars: try whole-bar shifts
def shifted(k): return {(o + 4 * k, p): h for (o, p), h in truth.items()}
best = max(range(-3, 4), key=lambda k: len(set(shifted(k)) & set(got)))
T = shifted(best)
hit = set(T) & set(got)
hands = sum(T[k] == got[k] for k in hit)
nb = int(max(o for o, _ in T) // 4) + 1
bars_t, bars_g = defaultdict(Counter), defaultdict(Counter)
for o, p in T: bars_t[int(o // 4)][p] += 1
for o, p in got: bars_g[int(o // 4)][p] += 1
pitch_ok = sum(sum((bars_t[b] & bars_g[b]).values()) for b in bars_t)
print(f"bar shift {best}; reference notes {len(T)}, score notes {len(got)}")
print(f"exact (bar + 16th position + pitch): recall {len(hit)}/{len(T)} = {100*len(hit)/len(T):.1f}%, "
      f"precision {len(hit)}/{len(got)} = {100*len(hit)/max(len(got),1):.1f}%")
print(f"right pitches in the right bar:     {pitch_ok}/{len(T)} = {100*pitch_ok/len(T):.1f}%")
print(f"right hand, of exact matches:       {hands}/{len(hit)} = {100*hands/max(len(hit),1):.1f}%")
bad = []
for b in range(nb):
    tb = {k for k in T if int(k[0] // 4) == b}; gb = {k for k in got if int(k[0] // 4) == b}
    miss, extra = tb - gb, gb - tb
    if miss or extra: bad.append((len(miss) + len(extra), b + 1, miss, extra))
print(f"bars exactly right: {nb - len(bad)}/{nb}")
name = pretty_midi.note_number_to_name
for _, b, miss, extra in sorted(bad, reverse=True)[:8]:
    fm = lambda S: " ".join(f"{name(p)}@{float(o % 4) + 1:g}" for o, p in sorted(S))
    print(f"  bar {b:2d}: missing [{fm(miss)}]  extra [{fm(extra)}]")
