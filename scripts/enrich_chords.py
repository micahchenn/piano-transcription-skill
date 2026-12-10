"""Richer chords, same arrangement: add jazz colour tones (9ths, 11ths, 13ths, b9 on dominants that
resolve to minor) inside the existing voicings, and rename the chord symbols to match.
Melody, rhythm and bass stay as they are: each added note is struck with a chord that is already
played (3+ notes together), sits below the melody and above the low register, at least a whole
step from every other note of the chord (a minor 3rd below the melody), and a chord gets at most
two new notes and never more than 7 in all (both hands).

Usage: python enrich_chords.py consensus.mid score.musicxml.json piece.json [--level 1|2]
then build, then  enrich_chords.py ... --prune score.musicxml.timed.mid  and repeat enrich + build until
nothing is pruned (it retries pruned notes in another octave and names chords from what stayed).
Writes into piece.json: "edits": {"add": [...]} and "chord_names": {"bar.beat": figure}, then rebuild.
--level 1 adds one colour tone per chord (subtle), 2 (default) up to two.
"""
import sys, json, re, argparse
from collections import defaultdict
import numpy as np, pretty_midi

ap = argparse.ArgumentParser()
ap.add_argument("mid"); ap.add_argument("info"); ap.add_argument("piece"); ap.add_argument("--level", type=int, default=2)
ap.add_argument("--prune", help="score.musicxml.timed.mid of a build with the added notes: remove added notes that "
                                "left a hand with more than 5 notes or a stretch wider than a 10th")
a = ap.parse_args()

if a.prune:
    cfg = json.load(open(a.piece, encoding="utf-8"))
    tm = pretty_midi.PrettyMIDI(a.prune)
    hands = {i.name: i.notes for i in tm.instruments}
    def hand_chord(hn, t):
        return sorted({n.pitch for n in hands[hn] if abs(n.start - t) < 0.06})
    keep, cut = [], []
    for s_, e_, nm in cfg["edits"]["add"]:
        p = pretty_midi.note_name_to_number(nm); bad = False
        for hn in hands:
            ch = hand_chord(hn, s_)
            if p in ch and (len(ch) > 5 or ch[-1] - ch[0] > 16): bad = True
        (cut if bad else keep).append([s_, e_, nm])
    cfg["edits"]["add"] = keep
    # remember the failed placements: the next enrich run tries another octave and renames to match
    cfg["enrich_skip"] = cfg.get("enrich_skip", []) + [[s_, pretty_midi.note_name_to_number(nm)] for s_, e_, nm in cut]
    json.dump(cfg, open(a.piece, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print(f"pruned {len(cut)} added notes that made a hand unplayable; {len(keep)} kept")
    sys.exit(0)
info = json.load(open(a.info, encoding="utf-8")); cfg = json.load(open(a.piece, encoding="utf-8"))
bt, bpb = info["bar_times"], info["beats_per_bar"]
_bs = info.get("bar_starts") or [i * bpb for i in range(len(bt))]   # bars may differ in length ("bar_beats")
import bisect as _bisect
# the harmony as transcribed, saved on the first run: later runs read a score whose symbols were renamed
if "enrich_base_chords" not in cfg: cfg["enrich_base_chords"] = info["chords"]
chords = sorted((float(o), f) for o, f in cfg["enrich_base_chords"])
notes = sorted([n for i in pretty_midi.PrettyMIDI(a.mid).instruments for n in i.notes], key=lambda n: n.start)

PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
def parse(fig):
    m = re.match(r"^([A-G])(-|#)?(.*?)(/.*)?$", fig)
    r = (PC[m.group(1)] + (-1 if m.group(2) == "-" else 1 if m.group(2) == "#" else 0)) % 12
    return m.group(1) + (m.group(2) or ""), r, m.group(3), m.group(4) or ""

def q_of(t):
    """recording time -> beats from the start of bar 1"""
    b = int(np.searchsorted(bt, t, side="right")) - 1
    b = min(max(b, 0), len(bt) - 2)
    return _bs[b] + (_bs[b + 1] - _bs[b]) * (t - bt[b]) / (bt[b + 1] - bt[b])

def chord_at(q):
    cur, nxt = None, None
    for i, (o, f) in enumerate(chords):
        if o <= q + 0.25: cur = (o, f); nxt = chords[i + 1][1] if i + 1 < len(chords) else None
    return cur, nxt

# colour tones by chord quality: (semitones above root, name of the result with 1 tone, with 2)
def plan(q, nxt):
    minor_next = nxt is not None and re.match(r"^[A-G](-|#)?m(?!aj)", nxt) is not None
    if q in ("maj7", "", "add9", "6"): return [14, 9], "Maj9", "Maj9"          # 9, then 13 (6)
    if q in ("m7", "m"): return [14, 17], "m9", "m11"
    if q == "7": return ([13, 20], "7b9", "7b9") if minor_next else ([14, 21], "9", "13")
    if q == "m7b5": return [17], "m11b5", "m11b5"
    if q in ("7sus4", "sus4"): return [14], q, q
    return [], None, None                                                     # dim, dim7, +: leave alone

groups = []
for n in notes:
    if groups and n.start - groups[-1][0] < 0.07: groups[-1][1].append(n)
    else: groups.append([n.start, [n]])

adds, names, done_half = [], {}, defaultdict(int)
SKIP = [(float(t_), int(p_)) for t_, p_ in cfg.get("enrich_skip", [])]
def skipped(t, p):            # times are compared with a tolerance: rounding put 31.2249 and 31.225 apart
    return any(sp == p and abs(st - t) < 0.01 for st, sp in SKIP)
# notes this script added before are replaced, not stacked
_prev = {(round(float(s_), 2), pretty_midi.note_name_to_number(nm)) for s_, e_, nm in cfg.get("edits", {}).get("add", [])}
notes = [n for n in notes if (round(n.start, 2), n.pitch) not in _prev]
for t, g in groups:
    if len(g) < 3 or len(g) >= 7: continue
    q = q_of(t)
    cur, nxt = chord_at(q)
    if cur is None: continue
    off, fig = cur
    root_name, r, qual, slash = parse(fig)
    tones, name1, name2 = plan(qual, nxt)
    if not tones: continue
    ps = sorted(n.pitch for n in g)
    top = ps[-1]; present = {p % 12 for p in ps}
    end = float(np.median([n.end for n in g]))
    added = []
    for iv in tones[:a.level]:
        pc = (r + iv) % 12
        if pc in present: added.append(iv); continue                     # already in the voicing
        best = None
        for p in range(55, top - 2):                                      # G3 up to a minor 3rd below the melody
            if p % 12 != pc: continue
            d = min(abs(p - x) for x in ps + [x[2] for x in adds if abs(x[0] - t) < 0.01])
            if d < 2 or top - p < 3 or skipped(t, p): continue
            if best is None or d > best[0] or (d == best[0] and abs(p - 64) < abs(best[1] - 64)): best = (d, p)
        if best is None or len(ps) + len(added) >= 7: continue
        adds.append((round(t, 3), round(max(end, t + 0.15), 3), best[1])); ps.append(best[1]); ps.sort()
        added.append(iv)
    if not added: continue
    nm = name2 if len(added) >= 2 else name1
    _i = _bisect.bisect_right(_bs, off + 1e-9) - 1; bar, beat = _i + 1, off - _bs[_i] + 1
    names[f"{bar}.{beat:g}"] = root_name + nm + slash

cfg.setdefault("edits", {})
cfg["edits"]["add"] = [[s, e, pretty_midi.note_number_to_name(p).replace("#", "#")] for s, e, p in adds]
cfg["chord_names"] = {**names, **cfg.get("chord_names_manual", {})}      # names set by hand win
json.dump(cfg, open(a.piece, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
print(f"added {len(adds)} colour tones to {len({s for s, _, _ in adds})} chords; renamed {len(names)} chord symbols")
for k in list(names)[:12]: print("  ", k, names[k])
