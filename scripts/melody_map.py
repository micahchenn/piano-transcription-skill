"""Print each bar's melody (top voice of the right hand) and chord symbols, to find verses/refrains.
Usage: python melody_map.py <score.musicxml>      (reads <score.musicxml>.json for chords)"""
import sys, json
from music21 import converter, stream
s = converter.parse(sys.argv[1]); rh = s.parts[0]
info = json.load(open(sys.argv[1] + ".json")); bpb = info["beats_per_bar"]
ch = {}
_bs = info.get("bar_starts") or [i * bpb for i in range(info["bars"] + 1)]   # bars may differ in length ("bar_beats")
import bisect
for b, f in info["chords"]: ch.setdefault(bisect.bisect_right(_bs, b + 1e-9), []).append(f.replace("-", "b"))
print("keys:", info["keys"])
for m in rh.getElementsByClass("Measure"):
    vs = m.getElementsByClass(stream.Voice); src = vs[0] if len(vs) else m
    mel = " ".join("-" if el.isRest else el.pitches[-1].nameWithOctave.replace("-", "b")
                   for el in src.notesAndRests if "ChordSymbol" not in el.classes)
    bt = info.get("bar_times"); at = f"{bt[m.number - 1]:7.2f}s" if bt and m.number <= len(bt) else ""
    print(f"{m.number:4d} {at}  {mel:32s} | {' '.join(ch.get(m.number, []))}")
