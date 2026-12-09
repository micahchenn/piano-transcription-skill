"""Insert newly composed bars (an intro, a tag, an interlude) into a piano score.

Usage: python insert_bars.py score.musicxml bars.json out.musicxml
bars.json: a list of blocks, each inserted before bar `before` (bar numbers of the input score):
[{"before": 1, "label": "Intro", "double_bar": true,
  "bars": [{"chords": [[1, "D-Maj9"], [3, "Cm9"]],
            "rh": [[1, 2, "F4 A-4 C5 E-5"], [3, 0.5, "A-5"]],      # [beat (1-based), length in beats, pitches]
            "lh": [[1, 2, "D-2 A-2"], [3, 2, "F3 C4"]]}]}]
Pitches use music21 names (flats "-"). Each staff of a new bar is one voice; gaps become rests.
The first bar keeps the clef, key, time signature and tempo mark wherever the score now starts.
"""
import sys, json
from music21 import converter, stream, note, chord, harmony, expressions, bar, clef, key, meter, tempo

src, spec_path, out = sys.argv[1:4]
spec = json.load(open(spec_path, encoding="utf-8"))
s = converter.parse(src)
rh_part, lh_part = s.parts[0], s.parts[1]
ts = rh_part.recurse().getElementsByClass(meter.TimeSignature)[0]
bar_ql = ts.barDuration.quarterLength

def make_bar(events, cs_list=None):
    m = stream.Measure()
    for b, d, ps in events:
        names = ps.split()
        el = note.Note(names[0]) if len(names) == 1 else chord.Chord(names)
        el.quarterLength = d
        m.insert(b - 1, el)
    for b, fig in (cs_list or []):
        c = harmony.ChordSymbol(fig); c.writeAsChord = False
        m.insert(b - 1, c)
    m.makeRests(fillGaps=True, inPlace=True, timeRangeFromBarDuration=False, refStreamOrTimeRange=(0, bar_ql))
    m.makeBeams(inPlace=True)
    return m

for part in (rh_part, lh_part):
    ms = list(part.getElementsByClass("Measure"))
    orig = {m.number: m for m in ms}
    first = ms[0]
    new_order = []
    blocks = sorted(spec, key=lambda x: x["before"])
    for m in ms:
        for blk in [b for b in blocks if b["before"] == m.number]:
            staff = "rh" if part is rh_part else "lh"
            nb = [make_bar(bd.get(staff, []), bd.get("chords") if staff == "rh" else None) for bd in blk["bars"]]
            if blk.get("label") and part is rh_part: nb[0].insert(0, expressions.RehearsalMark(blk["label"]))
            if blk.get("double_bar", True): nb[-1].rightBarline = bar.Barline("light-light")
            if blk.get("text") and part is rh_part:
                te = expressions.TextExpression(blk["text"]); te.placement = "above"; nb[0].insert(0, te)
            new_order.extend(nb)
        new_order.append(m)
    # move clef / key / time signature / tempo from the old first bar to the new first bar
    if new_order[0] is not first:
        for cls in (clef.Clef, key.KeySignature, meter.TimeSignature, tempo.MetronomeMark):
            for el in list(first.getElementsByClass(cls)):
                first.remove(el); new_order[0].insert(0, el)
        for el in list(first.getElementsByClass(expressions.TextExpression)):   # tempo words ("Jazz ballad")
            first.remove(el); new_order[0].insert(0, el)
    # a pickup bar that is no longer first becomes a full bar: rests, then the pickup notes
    for m in ms:
        pad = float(m.paddingLeft or 0)
        if pad and m is not new_order[0]:
            for el in list(m.notesAndRests): el.offset = el.offset + pad
            for el in list(m.getElementsByClass(harmony.ChordSymbol)): el.offset = el.offset + pad
            m.paddingLeft = 0
            m.makeRests(fillGaps=True, inPlace=True, timeRangeFromBarDuration=False, refStreamOrTimeRange=(0, bar_ql))
    for m in ms: part.remove(m)
    off = 0.0
    for i, m in enumerate(new_order):
        m.number = i + 1
        part.insert(off, m); off += bar_ql
s.write("musicxml", fp=out)
# keep the tempo words printed above the staff, as build_score.py does
import re
x = open(out, encoding="utf-8").read()
x = re.sub(r'<direction>(\s*<direction-type>\s*<words)', r'<direction placement="above">\1', x)
open(out, "w", encoding="utf-8").write(x)
print("bars:", len(new_order), "wrote", out)
