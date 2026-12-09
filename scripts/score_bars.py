"""Print each bar of a MusicXML as RH/LH notes: beat position (1-based), pitches, length in beats ("~" = tied on).
Usage: python score_bars.py score.musicxml 1,2,3   (for proofreading against a reference or the recording)"""
import sys
from music21 import converter
s = converter.parse(sys.argv[1])
for b in [int(x) for x in sys.argv[2].split(",")]:
    for p, nm in zip(s.parts, ("RH", "LH")):
        m = p.measure(b)
        ev = []
        for n in m.recurse().notes:
            if type(n).__name__ == "ChordSymbol": continue
            o = float(n.getOffsetInHierarchy(m)) + 1
            ps = "+".join(x.nameWithOctave for x in n.pitches)
            ev.append((o, f"{o:.2f}:{ps}({float(n.quarterLength):.2f})" + ("~" if n.tie and n.tie.type in ("start", "continue") else "")))
        print(f"bar {b} {nm}:", " ".join(e for _, e in sorted(ev)))
