"""Verified note MIDI + Beat This! beats/downbeats -> engraved-ready piano MusicXML.

Usage: python build_score.py <notes.mid> <beats.npz> <out.musicxml> <piece.json>

piece.json (every field optional):
  {"title": "...", "beats_per_bar": 3,            # default: most common bar length from the downbeats
   "keys": [[1, "D"], [79, "E"]],                  # bar -> key (music21 names, lowercase = minor); default: auto
   "tempo_text": "Gently", "tempo_bpm": 68,        # default bpm: from the beat tracker
   "sections": {"1": "Intro", "13": "Verse 1"},    # bar -> rehearsal mark
   "meter": "6/8",                                 # x/4 or compound 6/8, 9/8, 12/8 (beats = dotted quarters)
   "beat_ql": 2,                                   # tracker beat = half note (fast 4/4, 2/2); default 1 (1.5 compound)
   "triplets": "auto",                             # auto (per beat) | off | all (swing / triplet feel)
   "edits": {"remove": [[61.42, "F#4"]],           # proofreading fixes, by recording time (s) + pitch
             "add": [[61.40, 61.90, "G4"]]},
   "hand_split": {"12-14": "C4"}}                  # force LH < pitch <= RH in these bars
Writes <out.musicxml>, <out.musicxml>.json (chords, keys, bar start times, uncertain bars) and
<out.musicxml>.timed.mid (the notated notes mapped back to recording time, for verify.py).
"""
import sys, copy, bisect
from fractions import Fraction as F
from math import floor, ceil
import numpy as np, pretty_midi
from music21 import (stream, note, chord, meter, key, clef, metadata, layout, duration, harmony, pitch, expressions, tempo as m21tempo, bar, tie)
import json

mid_path, beats_path, out_path, cfg_path = sys.argv[1:5]
cfg = json.load(open(cfg_path, encoding="utf-8")) if cfg_path != "-" else {}
title = cfg.get("title", "")

pm = pretty_midi.PrettyMIDI(mid_path)
notes = sorted([n for inst in pm.instruments for n in inst.notes], key=lambda n: (n.start, n.pitch))
notes = [n for n in notes if n.velocity >= 15 and n.end - n.start > 0.03]
# proofreading edits (times in seconds of the recording, as verify.py reports them)
_ed = cfg.get("edits", {}); _nrm = 0
for t_, nm in _ed.get("remove", []):
    p_ = pretty_midi.note_name_to_number(nm); before = len(notes)
    notes = [n for n in notes if not (n.pitch == p_ and abs(n.start - t_) < 0.08)]
    _nrm += before - len(notes)
    if before == len(notes): print(f"WARNING edit remove {nm} @ {t_}s matched no note")
for s_, e_, nm in _ed.get("add", []):
    notes.append(pretty_midi.Note(80, pretty_midi.note_name_to_number(nm), float(s_), float(e_)))
notes.sort(key=lambda n: (n.start, n.pitch))
print("notes:", len(notes), f"(edits: -{_nrm} +{len(_ed.get('add', []))})" if _ed else "")

bz = np.load(beats_path); B = bz["beats"]; DB = bz["downbeats"]
# beats the tracker missed under a held note, set by ear: "beats_add": [224.90] (seconds)
if cfg.get("beats_add"): B = np.array(sorted(set(np.round(np.concatenate([B, cfg["beats_add"]]), 3))))
COMPOUND = False
if cfg.get("meter"):
    _num, _den = map(int, str(cfg["meter"]).split("/"))
    COMPOUND = _den == 8 and _num % 3 == 0 and _num >= 6
    cfg["beats_per_bar"] = _num // 3 if COMPOUND else _num
S = F(3, 2) if COMPOUND else F(1)          # quarterLength of one tracker beat
if cfg.get("beat_ql"):                     # the tracker's beat is e.g. a half note (2): fast 4/4, cut time
    S = F(cfg["beat_ql"]).limit_denominator(4)
    if cfg.get("meter"):
        cfg["beats_per_bar"] = int(F(_num * 4, _den) / S)
TS_STR = cfg.get("meter") or None
TRIP = "all" if COMPOUND else cfg.get("triplets", "auto")
if cfg.get("beats_per_bar"):
    BPB = int(cfg["beats_per_bar"])
else:
    per = [int(np.sum((B >= a - 0.05) & (B < b - 0.05))) for a, b in zip(DB[:-1], DB[1:])]
    per = [x for x in per if 2 <= x <= 6]
    BPB = max(set(per), key=per.count) if per else 4
    # A tracker that marks every other beat as a downbeat suggests 2/4, but slow 2/4 is rare in
    # published music: at 80 bpm or slower a 2-beat bar is under ~1.5 s, so it's 4/4 (ballads, hymns).
    _beat = float(np.median(np.diff(B)))
    if BPB == 2 and _beat >= 0.75:
        BPB = 4; print("slow tempo: 4/4, not 2/4")
print("beats per bar:", BPB)
# downbeats set by hand for a passage the tracker lost (slow rubato endings: Amazing Grace's final
# verse came out a beat late for 10 bars, every chord change tied over the bar line):
# "downbeats_set": [298.48, 302.44, ...]. Tracker beats between the first and last are replaced by
# these downbeats and BPB beats between each pair: an even split, each beat moved onto a played
# onset within a quarter of a beat (so a held chord followed by late 8ths stays readable).
if cfg.get("downbeats_set"):
    _ds = sorted(float(x) for x in cfg["downbeats_set"])
    _keep = (B < _ds[0] - 0.05) | (B > _ds[-1] + 0.05)
    _on = np.array(sorted({round(n.start, 3) for n in notes}))
    _nb = list(B[_keep])
    for a, b in zip(_ds[:-1], _ds[1:]):
        _nb.append(a)
        for k in range(1, BPB):
            t_ = a + (b - a) * k / BPB
            near = _on[np.abs(_on - t_) < (b - a) / BPB / 4]
            _nb.append(float(near[np.argmin(np.abs(near - t_))]) if len(near) else t_)
    _nb.append(_ds[-1])
    B = np.array(sorted(_nb))
    DB = np.array(sorted([d for d in DB if d < _ds[0] - 0.05 or d > _ds[-1] + 0.05] + _ds))

# ------------------------------------------------------------------ metrical alignment
# Viterbi over tracker beats: state = bar phase (0..2); each tracker interval spans k beats.
# The tracker sometimes counts twice as fast for a passage (quarters instead of half notes): drop its
# in-between beats (closer than 3/4 of the piece's beat to the last kept one), never a downbeat.
_G0 = float(np.median(np.diff(B)))
_kept = [B[0]]
for t_ in B[1:]:
    if t_ - _kept[-1] >= 0.75 * _G0 or (len(DB) and np.min(np.abs(DB - t_)) < 0.06):
        _kept.append(t_)
if len(_kept) < len(B): print("double-time beats dropped:", len(B) - len(_kept))
B = np.array(_kept)
N = len(B)
dts = np.diff(B)
# local beat period, folded to the piece's median beat: when the tracker slips into counting every
# other beat (or half beats) for a while, the period must not follow it, or whole bars get lost
G = float(np.median(dts))
fold = dts / np.maximum(1, np.round(dts / G))
fold = np.where(dts < 0.7 * G, dts * np.maximum(1, np.round(G / np.maximum(dts, 1e-3))), fold)
def local_period(i):
    return np.median(fold[max(0, i - 8): i + 8])
P = np.array([local_period(i) for i in range(N - 1)])

bass_w = np.zeros(N)
for n in notes:
    i = int(np.argmin(np.abs(B - n.start)))
    if abs(B[i] - n.start) < 0.12 and n.pitch < 55:
        bass_w[i] += min(n.end - n.start, 2.0) * n.velocity / 127
bass_w = bass_w / (np.convolve(bass_w, np.ones(12) / 12, "same") + 1e-6)
db_ev = np.array([np.exp(-np.min((DB - t) ** 2) / (2 * 0.06 ** 2)) for t in B])
if cfg.get("ignore_downbeats"): db_ev = np.zeros(N)

def emit(i, ph):
    e = 2.5 * db_ev[i] + 0.6 * min(bass_w[i], 3)
    return e if ph == 0 else -1.0 * db_ev[i]

ON_T = np.array(sorted({round(n.start, 3) for n in notes}))
K = list(range(0, 2 * BPB + 1))     # the tracker can skip a whole held bar (or two) at once
# "beat_counts": {"307.56": 1}: the tracker interval starting at that time (s) spans exactly k beats
# (a ritardando the tracker counted as 3 beats where 2 were played). "ignore_downbeats": true scores
# bar phase from the bass alone, for performances whose held stanza endings ("bar_beats") make the
# tracker's downbeats disagree with one bar phase.
_BC = {float(t_): int(k_) for t_, k_ in cfg.get("beat_counts", {}).items()}
def _forced_k(i):
    for t_, k_ in _BC.items():
        if abs(B[i] - t_) < 0.06: return k_
    return None
def trans(i, k):
    fk = _forced_k(i)
    if fk is not None and k != fk: return -1e9
    r = dts[i] / P[i]
    if k == 0:
        return (-6.0 if r < 0.7 else -50.0) - (6.0 if not cfg.get("irregular_bars") and i < N - 1 - 2 * BPB else 0)
    # Published music almost never changes bar length mid-piece, but a beat tracker drifting half a
    # bar out of phase for a dozen bars is common (it did for a jazz ballad, checked against the
    # publisher's score). So an interval notated as more or fewer beats than elapsed, which shifts the
    # bar phase, is very costly: the one phase most of the evidence supports wins for the whole piece.
    # "irregular_bars": true allows real 2/4 bars. The last two bars are exempt, since a final
    # ritardando or fermata stretches beats beyond recognition. The starting phase is free (pickups).
    strict = not cfg.get("irregular_bars") and i < N - 1 - 2 * BPB
    # (a slowing beat, k < r, is a ritardando: only penalised where the phase must hold)
    if strict: jump = 30.0 if abs(r - k) > 0.5 else 0.0
    else:
        jump = 6.0 if k >= 2 and r < k - 0.5 else 0.0
        # closing bars: a long held chord is a fermata / final ritardando, not silent beats. Each beat
        # invented where nothing is played costs, so 3.5 s of held chord stays one slow beat.
        if k >= 2 and not cfg.get("irregular_bars"):
            seg = dts[i] / k
            for j in range(1, k):
                tl = B[i] + j * seg
                if not len(ON_T) or np.min(np.abs(ON_T - tl)) > 0.15 * seg: jump += 2.0
    return -3.0 * (np.log(r / k)) ** 2 - (0 if k == 1 else 1.0) - jump

score = np.full((N, BPB), -1e18); back = np.zeros((N, BPB, 2), int)
for ph in range(BPB): score[0, ph] = emit(0, ph)
for i in range(1, N):
    for ph in range(BPB):
        best = (-1e18, 0, 0)
        for k in K:
            q = (ph - k) % BPB
            v = score[i - 1, q] + trans(i - 1, k)
            if v > best[0]: best = (v, q, k)
        score[i, ph] = best[0] + emit(i, ph); back[i, ph] = best[1:]
ph = int(score[-1].argmax()); ks = []
for i in range(N - 1, 0, -1):
    q, k = back[i, ph]; ks.append(k); ph = q
ks = ks[::-1]
M = np.concatenate([[ph], ph + np.cumsum(ks)]).astype(float)
print("beat-gap fills:", sum(k > 1 for k in ks), "merged beats:", sum(k == 0 for k in ks))
import os as _os
if _os.environ.get("BS_DEBUG"):
    for i_, k_ in enumerate(ks):
        r_ = dts[i_] / P[i_]
        if abs(r_ - k_) > 0.4 or i_ >= len(ks) - 10: print(f"  interval {i_} at {B[i_]:.2f}s: {dts[i_]:.2f}s = {r_:.2f} beats, notated {k_}")
# keep strictly increasing for interpolation (merged beats share a position)
keep = np.concatenate([[True], np.diff(M) > 0])
Bt, Mt = list(B[keep]), list(M[keep])
# beats the tracker skipped: place each on the nearest played onset (if one is close), not on a straight line
ost = np.array(sorted({round(n.start, 3) for n in notes}))
fill_t, fill_m, unfilled = [], [], []
for t_a, t_b, m_a, m_b in zip(Bt[:-1], Bt[1:], Mt[:-1], Mt[1:]):
    k_ = int(round(m_b - m_a))
    for j_ in range(1, k_):
        t_lin = t_a + (t_b - t_a) * j_ / k_
        near_ = ost[np.abs(ost - t_lin) < 0.15 * (t_b - t_a) / k_] if len(ost) else []
        fill_t.append(float(near_[np.argmin(np.abs(near_ - t_lin))]) if len(near_) else t_lin); fill_m.append(m_a + j_)
        if not len(near_): unfilled.append(m_a + j_)          # nothing played there: a real gap (fermata)
order_ = np.argsort(np.array(Mt + fill_m))
Bt, Mt = np.array(Bt + fill_t)[order_], np.array(Mt + fill_m, float)[order_]
ok_ = np.concatenate([[True], np.diff(Bt) > 0]); Bt, Mt = Bt[ok_], Mt[ok_]
p0, p1 = float(np.median(fold[:8])), float(np.median(fold[-8:]))
def to_q(t):
    if t < Bt[0]: return Mt[0] - (Bt[0] - t) / p0
    if t > Bt[-1]: return Mt[-1] + (t - Bt[-1]) / p1
    return float(np.interp(t, Bt, Mt))

def to_t(q):
    """inverse of to_q: beat position -> seconds in the recording"""
    q = float(q)
    if q < Mt[0]: return Bt[0] - (Mt[0] - q) * p0
    if q > Mt[-1]: return Bt[-1] + (q - Mt[-1]) * p1
    return float(np.interp(q, Mt, Bt))

# ------------------------------------------------------------------ onset groups (rolled chords merged)
groups = []
for n in notes:
    if groups and n.start - groups[-1]["t"] < 0.07:
        groups[-1]["notes"].append(n)
    else:
        groups.append({"t": n.start, "notes": [n]})
# slower rolls (Amazing Grace bar 6: D2 … C4 E4 … F#4 D3 B4 over 0.31 s) came out as a 16th then the
# chord. Onset groups following each other by < 0.13 s (faster than any written value at piano-ballad
# tempi), all of whose notes are held, with no key struck twice, are one chord, printed with an arpeggio line.
_merged = []
for g in groups:
    if _merged:
        h = _merged[-1]
        last = max(n.start for n in h["notes"])
        if (g["t"] - last < 0.13 and g["t"] - h["t"] < 0.4
                and all(n.end - n.start > 0.3 for n in h["notes"] + g["notes"])
                and not ({n.pitch for n in g["notes"]} & {n.pitch for n in h["notes"]})):
            h["notes"] += g["notes"]; h["roll"] = True; h.setdefault("subs", [h["t"]]).append(g["t"]); continue
    _merged.append(g)
groups = [g for g in _merged]
def _metric_dist(t):   # how far an onset is from a beat (or, a little worse, from an 8th)
    q = to_q(t); return min(abs(q - round(q)), abs(q * 2 - round(q * 2)) / 2 + 0.08)
for g in groups:       # a roll is placed where its part nearest the beat lands, not where it starts
    if g.get("subs"): g["t"] = min(g["subs"], key=_metric_dist)
for g in groups:   # a roll's two or three notes are only a roll when it makes a real chord
    spread_ = max(n.start for n in g["notes"]) - min(n.start for n in g["notes"])
    if g.get("roll") and (len(g["notes"]) < 4 or spread_ < 0.2): g["roll"] = False   # mark only audible rolls

# ---- rhythm grid per beat: straight (8ths, 16ths if clearly) or triplet (8th-triplets; 16th-sextuplets in compound)
def beat_of(q): return floor(q + 0.1)          # an onset slightly early belongs to the next beat
gq = [to_q(g["t"]) for g in groups]
offb = {}
for q in gq:
    f = q - beat_of(q)
    if min(abs(f), abs(f - 1)) > 0.1: offb.setdefault(beat_of(q), []).append(f)
def err(f, den): return abs(f - round(f * den) / den)
TRIPB = set()
if TRIP == "all":
    TRIPB = None                                     # every beat
elif TRIP == "auto":
    for b, fs in offb.items():
        et = np.mean([err(f, 3) for f in fs]); eb = np.mean([err(f, 4) for f in fs])
        worst = max(err(f, 3) for f in fs)
        if (len(fs) >= 2 and worst < 0.09 and et < eb - 0.025) or (len(fs) == 1 and et < 0.035 and eb > 0.06):
            TRIPB.add(b)
    # a lone ambiguous offbeat between triplet beats follows its neighbours
    for b, fs in offb.items():
        if b not in TRIPB and (b - 1 in TRIPB or b + 1 in TRIPB) and \
           all(err(f, 3) <= err(f, 4) + 0.01 and err(f, 3) < 0.09 for f in fs):
            TRIPB.add(b)
def is_trip(b): return TRIPB is None or b in TRIPB
def snap(q):
    if is_trip(beat_of(q)):
        q3 = F(round(q * 3), 3)
        return q3 if (abs(q - q3) < 0.12 or not COMPOUND) else F(round(q * 6), 6)
    q8 = F(round(q * 2), 2)
    return q8 if abs(q - q8) < 0.13 else F(round(q * 4), 4)
print("triplet beats:", "all" if TRIPB is None else len(TRIPB))

# a beat holding exactly 4 (straight) or 3 (triplet) roughly even attacks starting on the beat is
# even subdivisions, however much the tempo stretches inside it (ritardando, rubato)
even = {}
_byb = {}
for gi_, q in enumerate(gq): _byb.setdefault(beat_of(q), []).append(gi_)
for b_, idx in _byb.items():
    n_ = 3 if is_trip(b_) else 4
    if len(idx) != n_: continue
    qs = [gq[i] for i in idx]
    if abs(qs[0] - b_) > 0.12 or qs[-1] - b_ > 0.95: continue
    gaps = np.diff(qs + [b_ + 1])
    if np.std(gaps) / np.mean(gaps) < 0.4:
        for k_, i in enumerate(idx): even[i] = b_ + F(k_, n_)
print("even-subdivision beats:", len(even) // 4 if even else 0)
ev = []  # (onset_q, end_q, pitch)
ROLL_Q = {}  # onset of a rolled chord -> {pitch: played start (s)}, for the arpeggio line
for gi_, (g, qg) in enumerate(zip(groups, gq)):
    on = even.get(gi_, snap(qg)); trip = is_trip(beat_of(qg)); unit = F(1, 3) if trip else F(1, 4)
    if g.get("roll"): ROLL_Q[on] = {n.pitch: n.start for n in g["notes"]}
    for n in g["notes"]:
        # minimum length: one grid step (an 8th for straight notes held > 0.2 s)
        ev.append([on, max(snap(to_q(n.end)), on + (2 * unit if n.end - n.start > 0.2 and not trip else unit)), n.pitch])
first_bar = floor(min(e[0] for e in ev) / BPB) * BPB
# "start_shift": beats to move bar 1 later (an intro the bar phase put on beat 3 while the tune, played
# with held stanza endings, needs it on beat 1). Use with "bar_beats".
first_bar += int(cfg.get("start_shift", 0))
# ---- bar layout. "bar_beats": {"22": 2} makes bar 22 a 2-beat bar (2/4), as engravers write a held
# stanza ending the performer stretched by two beats (Draw Me Nearer: every "side" held 2 beats longer,
# which put each following stanza on beat 3). Keys are the printed layout's bar numbers (pickup = 1).
_BB = {int(k_): int(v_) for k_, v_ in cfg.get("bar_beats", {}).items()}
_BST = [0]
def bar_start(i):
    """beat position where bar index i (0-based) starts"""
    while len(_BST) <= i: _BST.append(_BST[-1] + _BB.get(len(_BST), BPB))
    return _BST[i]
def bar_len(i): return _BB.get(i + 1, BPB)
def bar_index(q):
    """0-based index of the bar holding beat position q"""
    i = 0
    while bar_start(i + 1) <= q + 1e-9: i += 1
    return i
def pos_in_bar(q): return q - bar_start(bar_index(q))
for e in ev: e[0] -= first_bar; e[1] -= first_bar
ROLL_Q = {q - first_bar: v for q, v in ROLL_Q.items()}
# regroup by quantized onset
byon = {}
for on, off, p in ev:
    d = byon.setdefault(on, {})
    d[p] = max(d.get(p, 0), off)
ons = sorted(byon)

# ------------------------------------------------------------------ hand assignment (Viterbi over split points)
def span_cost(ps):
    if len(ps) <= 1: return 0.0
    s = ps[-1] - ps[0]
    c = 0.0 if s <= 12 else (3.0 * (s - 12) if s <= 15 else 40.0 + 10 * (s - 15))
    if len(ps) > 5: c += 100
    return c
def zone_cost(lh, rh):
    c = 0.0
    c += sum(max(0, p - 64) * 0.4 for p in lh)   # LH above E4 is unusual
    c += sum(max(0, 57 - p) * 0.4 for p in rh)   # RH below A3 is unusual
    return c

INF = 1e18
FORCED = {}   # bar -> split pitch (notes below go to LH)
FORCED_AT = {}  # (bar, from beat) -> split pitch, for "16.3": "A3" (bar 16 from beat 3 on)
for rng, nm in cfg.get("hand_split", {}).items():
    if "." in str(rng):
        b_, bt_ = str(rng).split("."); FORCED_AT[(int(b_), float(bt_))] = pretty_midi.note_name_to_number(nm)
        continue
    a_, _, z_ = str(rng).partition("-")
    for b_ in range(int(a_), int(z_ or a_) + 1): FORCED[b_] = pretty_midi.note_name_to_number(nm)
def forced_split(on):
    bar_, beat_ = bar_index(on) + 1, float(pos_in_bar(on)) + 1
    hits = [(bt_, s_) for (b_, bt_), s_ in FORCED_AT.items() if b_ == bar_ and bt_ <= beat_ + 1e-6]
    return max(hits)[1] if hits else FORCED.get(bar_)
# a note held for a beat or more while at least two faster notes are played above it is a held lower
# voice (the left hand holding while the right plays figuration): costs extra in the RH
_ons_arr = list(ons)
held_low = {}
for gi_, on_ in enumerate(_ons_arr):
    for p_ in byon[on_]:
        end_ = byon[on_][p_]
        if end_ - on_ < 1: continue
        later = [o2 for o2 in _ons_arr[gi_ + 1:gi_ + 12] if o2 < end_ - F(1, 8)]
        if len(later) >= 2 and all(min(byon[o2]) > p_ for o2 in later):
            held_low.setdefault(gi_, set()).add(p_)
print("held lower-voice notes:", sum(len(v) for v in held_low.values()))
prev = None  # states: (cost, LH window, RH window, back index, split, hands used, RH held note)
hist = []
for gi, on in enumerate(ons):
    ps = sorted(byon[on])
    dt = float(on - ons[gi - 1]) if gi else 4.0
    agility = 1.0 / max(dt, 0.25) ** 0.5
    fs_ = forced_split(on)
    states = []
    for s in range(len(ps) + 1):
        lh, rh = ps[:s], ps[s:]
        local = span_cost(lh) + span_cost(rh) + zone_cost(lh, rh)
        if fs_ is not None and s != sum(p < fs_ for p in ps): local += 1e6
        if not rh and len(ps) >= 2 and ps[-1] >= 67: local += 8  # high top note: melody belongs to RH
        local += 2.0 * sum(1 for p in rh if p in held_low.get(gi, ()))
        # each hand's position = (lowest, highest) note it is playing: a hand reaching outside the
        # range it was just playing in costs more than one staying inside it
        lpos = (lh[0], lh[-1]) if lh else None; rpos = (rh[0], rh[-1]) if rh else None
        if prev is None:
            states.append((local, lpos or (48, 48), rpos or (72, 72), -1, s, (bool(lh), bool(rh)),
                           (rh[0], max(byon[on][p] for p in rh)) if rh else (0, -1)))
            continue
        best = (INF,)
        for j, (pc, pl, pr, _, _, plast, phold) in enumerate(prev):
            c = pc + local
            # the RH is still holding a (melody) note: a lone new note below it goes to the free LH
            if rh and not lh and phold[1] > on + F(1, 4) and rh[-1] < phold[0]: c += 1.5
            # a run of single notes stays in the hand that is playing it
            if len(ps) == 1 and dt < 1 and plast != (bool(lh), bool(rh)) and plast in ((True, False), (False, True)):
                c += 0.8 * agility
            # each note prefers the hand that just played nearest to it (arpeggios stay in one hand)
            c += 0.2 * agility * (sum(max(0, pl[0] - p, p - pl[1]) for p in lh) +
                                  sum(max(0, pr[0] - p, p - pr[1]) for p in rh))
            # a hand covers ~an octave without moving: its window grows with the notes it plays while
            # the window stays within 12 semitones; beyond that the hand relocates (and that costs)
            def frame(pos, w):
                u = (min(pos[0], w[0]), max(pos[1], w[1]))
                if u[1] - u[0] <= 12: return u, 0.0
                return pos, (abs(pos[0] - w[0]) + abs(pos[1] - w[1])) / 2
            nl, nr = pl, pr
            if lh:
                nl, mv = frame(lpos, pl)
                c += 0.25 * agility * mv + (6 if sum(lpos) / 2 - sum(pl) / 2 > 9 and dt < 1 else 0)
            if rh:
                nr, mv = frame(rpos, pr)
                c += 0.25 * agility * mv + (6 if sum(pr) / 2 - sum(rpos) / 2 > 9 and dt < 1 else 0)
            # hands must not cross
            if lh and not rh and lh[-1] > pr[0] + 2: c += 10
            if rh and not lh and rh[0] < pl[1] - 2: c += 10
            if c < best[0]:
                best = (c, nl, nr, j, s, (bool(lh), bool(rh)),
                        (rh[0], max(byon[on][p] for p in rh)) if rh else phold)
        states.append(best)
    hist.append(states); prev = states
j = int(np.argmin([s[0] for s in prev])); split = [0] * len(ons)
for gi in range(len(ons) - 1, -1, -1):
    st = hist[gi][j]; split[gi] = st[4]; j = st[3]

RH, LH = [], []  # (on, off, pitch)
for gi, on in enumerate(ons):
    ps = sorted(byon[on]); s = split[gi]
    for p in ps[:s]: LH.append((on, byon[on][p], p))
    for p in ps[s:]: RH.append((on, byon[on][p], p))
# accompaniment notes struck a 16th before a beat are early attacks of that beat -- but only when
# the music around them is not moving in 16ths (then they are real notes: Bach, Alberti bass, runs)
ALL_ON = set(byon)
def unanticipate(evs, keep_top=False):
    tops = {}
    for on, off, p in evs: tops[on] = max(tops.get(on, 0), p)
    mine = {on for on, _, _ in evs}
    out, moved = [], 0
    nxt_top = tops  # top note of this hand at each onset
    by_on = {}
    for on, off, p in evs: by_on.setdefault(on, []).append(p)
    for on, off, p in evs:
        b = on - F(3, 4)
        sixteenths = (b + F(1, 4)) in ALL_ON or (b + F(1, 2)) in mine or (b - F(1, 4)) in ALL_ON
        # an inner note of the next chord caught a 16th early, under a melody 8th on the "and"
        # (The First Noel bar 14: C#5 on 3.5, D4 at 3.75 = bottom of bar 15's G chord). Not real
        # 16th motion: it sits well below the note before it and under the next beat's top note.
        before = [tops[on - k] for k in (F(1, 4), F(1, 2), F(3, 4)) if (on - k) in tops]  # melody earlier in the beat
        inner_early = (on % 1 == F(3, 4) and before and max(before) - p >= 5
                       and nxt_top.get(on + F(1, 4), 0) > p
                       and (b + F(1, 4)) not in ALL_ON and (b - F(1, 4)) not in ALL_ON)
        # a chord rolled up from the bottom (D4 … G4 … D5 over ~0.17 s) caught its bottom note a 16th
        # early: the next chord in this hand doubles it an octave+ higher and sits wholly above it
        nxt = by_on.get(on + F(1, 4), [])
        rolled = (on % 1 == F(3, 4) and len(by_on.get(on, [])) == 1 and (b + F(1, 4)) not in mine
                  and nxt and min(nxt) > p and any(q % 12 == p % 12 and q > p for q in nxt))
        # never move a note onto a beat where this hand strikes its semitone neighbour: that is a
        # chromatic passing note (A–B–C–C# bass walk), and moved it prints as a C/C# clash
        if any(abs(q - p) == 1 for q in by_on.get(on + F(1, 4), [])):
            out.append((on, off, p)); continue
        # struck together with the melody note, which stays on its 16th, at the interval the previous chord
        # had below its melody (parallel 6ths/3rds): harmony of that melody note, not an early attack of the next beat (Joy to the World intro: B5 over D5 on the last 16th,
        # parallel sixths D6/F#5 C#6/E5 B5/D5 into A5)
        _pv = [o_ for o_ in by_on if on - 1 <= o_ < on and len(by_on[o_]) >= 2]
        if keep_top and on % 1 == F(3, 4) and p < tops[on] and _pv and any(
                abs((tops[on] - p) - (max(by_on[o_]) - q)) <= 1 for o_ in [max(_pv)] for q in by_on[o_] if q < max(by_on[o_])):
            out.append((on, off, p)); continue
        if (inner_early or rolled) and (on + F(1, 4)) in ALL_ON:
            on = on + F(1, 4); off = max(off, on + F(1, 4)); moved += 1
        elif on % 1 == F(3, 4) and not sixteenths and (on + F(1, 4)) in ALL_ON and not (keep_top and p == tops[on]):
            on = on + F(1, 4); off = max(off, on + F(1, 4)); moved += 1
        out.append((on, off, p))
    return out, moved
LH, m1 = unanticipate(LH)
RH, m2 = unanticipate(RH, keep_top=True)
print("RH notes", len(RH), "LH notes", len(LH), "anticipations moved:", m1 + m2)
# a right-hand note the pedal kept sounding ends when the hand's next chord strikes a note a step away
# (1-2 semitones): that is the line moving on (melody C#6 -> B5, G4 -> F#4), not a held voice. Left
# held, it printed the melody as two overlapping voices with seconds between them (Joy to the World).
_rh_on = sorted({on for on, _, _ in RH}); _rh_at = {}
for on, off, p in RH: _rh_at.setdefault(on, []).append(p)
_nstep = 0
for i_, (on, off, p) in enumerate(RH):
    j_ = bisect.bisect_right(_rh_on, on)
    if j_ >= len(_rh_on) or off <= _rh_on[j_]: continue
    nx_ = _rh_at[_rh_on[j_]]; top_ = p == max(_rh_at[on])
    # same role only: the melody stepping to the next melody note, or an inner note to an inner note
    if any(1 <= abs(q - p) <= 2 and (q == max(nx_)) == top_ for q in nx_):
        RH[i_] = (on, _rh_on[j_], p); _nstep += 1
print("RH notes ended at a step in their line:", _nstep)

# ------------------------------------------------------------------ voices
def to_voices(evs, top=True, max_len=6):
    """voice 1 = melody line (top for RH / bottom for LH) with chord-mates; voice 2 = moving inner notes."""
    g = {}
    for on, off, p in evs: g.setdefault(on, []).append((p, off))
    o = sorted(g)
    v1, v2 = [], []
    cur = None  # (pitch, end, onset) of the sustained voice-1 lead note
    for on in o:
        items = sorted(g[on], reverse=top)
        lead_p, lead_end = items[0]
        # a second voice only under/over a note really held (a beat or more), not finger-legato overlap
        inner = cur is not None and cur[1] - cur[2] >= 1 and on < cur[1] - 0.24 and (
            (top and lead_p < cur[0]) or (not top and lead_p > cur[0]))
        if inner:
            v2.append((on, [p for p, _ in items], max(e for _, e in items)))
        else:
            same = [p for p, e in items if abs(e - lead_end) <= 0.5]
            rest = [p for p, e in items if abs(e - lead_end) > 0.5]
            v1.append((on, same, lead_end))
            if rest: v2.append((on, rest, max(e for p, e in items if p in rest)))
            cur = (lead_p, lead_end, on)
    return v1, v2

def clip(seq, max_len=6, inner=False, lh=False):
    out = []
    for i, (on, ps, end) in enumerate(seq):
        nxt = seq[i + 1][0] if i + 1 < len(seq) else on + BPB
        gap = nxt - on
        if gap <= 1 or end >= nxt - F(3, 4):
            d = gap                      # legato / pedalled: hold until the next note
        else:
            den = 3 if (F(on).denominator % 3 == 0 or F(gap).denominator % 3 == 0) else 2
            if den == 2 and F(on).denominator == 4: den = 4   # a note starting on a 16th is measured in 16ths
            # at least a beat, on the grid; an off-beat note at least to the next beat (not a full beat,
            # which tied a 16th pickup on 3.75 into the next bar as a dotted 8th: The First Noel bar 9-10)
            floor_ = F(1) if (F(on) % 1 == 0 or not inner) else F(int(F(on)) + 1) - F(on)
            d = max(floor_, F(round(min(end - on, gap) * den), den))
            if gap - d < F(1, 2): d = gap
        # inner voice: don't stretch a note across the bar line when it was let go before it (a pedalled
        # 16th pickup was tied into the next bar; its voice-2 rests are hidden, so stopping costs nothing)
        bar_end = F(bar_start(bar_index(F(on)) + 1))
        if inner and on + d > bar_end and end <= bar_end + F(1, 4): d = bar_end - on
        d = min(d, max_len)
        # left-hand figuration: a note struck on a 16th (the 2nd or 4th of a broken chord) lasts to the
        # next beat at most; the pedal holds it. Otherwise a 16th arpeggio prints as held notes of
        # 1¾ beats starting off the beat (Amazing Grace interlude, bars 58-67).
        if lh and F(on).denominator == 4: d = min(d, F(floor(on)) + 1 - F(on))
        out.append((on, sorted(set(ps)), d))
    return out

def stop_at_step(va, vb):
    """A note printed held while the same hand strikes the key a step away (1-2 semitones) ends there:
    the hand can't hold D4 while it plays D#4, and the page shows a second clash that isn't played.
    clip() holds a voice's note until that voice's next note, which can run past a chord in the other
    voice (O Come, All Ye Faithful bars 25, 63: an inner D4 printed through a D#4)."""
    strikes = sorted({(on, p) for on, ps, _ in va + vb for p in ps})
    # only the moving inner voice: a held melody (or bass) note over an inner line a step away is
    # real and playable (a suspension, finger 5 holding while 4 moves)
    nv = []
    for on, ps, d in vb:
        cut = [t for t, q in strikes if on < t < on + d and any(1 <= abs(q - p) <= 2 for p in ps)]
        if cut and min(cut) - on >= F(1, 4): d = min(cut) - on
        nv.append((on, ps, d))
    return va, nv

def time_order_accidentals(part):
    """Accidentals in playing order across both voices of a staff. music21 walks voice 1 and then
    voice 2, so an inner E4 on beat 1 got a natural because an E#4 on beat 3 (other voice) came first
    in its walk (O Come, All Ye Faithful bars 56, 63). Rule: an accidental shows when the note's
    alteration differs from what the key and earlier notes of the bar (same octave) set; a courtesy
    one when the previous bar altered that note and this bar hasn't touched it yet."""
    ks_alt = {}; prev_bar = {}
    for meas in part.getElementsByClass("Measure"):
        for ks_ in meas.getElementsByClass(key.KeySignature):     # a key change sits in its bar
            ks_alt = {p_.step: p_.alter for p_ in ks_.alteredPitches}
        evs = []
        for n_ in meas.recurse().notes:
            if n_.duration.isGrace: continue
            off_ = float(n_.getOffsetInHierarchy(meas))
            for pt in n_.pitches: evs.append((off_, pt, n_))
        evs.sort(key=lambda e: e[0])
        state = {}; this_bar = {}
        for off_, pt, n_ in evs:
            k_ = (pt.step, pt.octave); alt_ = pt.alter
            tied_on = n_.tie is not None and n_.tie.type in ("stop", "continue")
            if tied_on and off_ == 0:            # held over the bar line: no new accidental
                if pt.accidental is not None: pt.accidental.displayStatus = False
                state[k_] = alt_; continue
            cur = state.get(k_, ks_alt.get(pt.step, 0))
            show = alt_ != cur or (k_ not in state and prev_bar.get(k_, alt_) != alt_)
            if show:
                if pt.accidental is None: pt.accidental = pitch.Accidental(alt_)
                pt.accidental.displayStatus = True
            elif pt.accidental is not None:
                pt.accidental.displayStatus = False
            state[k_] = alt_
            this_bar[k_] = alt_
        # the alterations still in force at the bar line (the last one of each note), if not the key's
        prev_bar = {k_: a_ for k_, a_ in this_bar.items() if a_ != ks_alt.get(k_[0], 0)}

rh1, rh2 = to_voices(RH, top=True)
rh1, rh2 = clip(rh1), clip(rh2, inner=True)
lh1, lh2 = to_voices(LH, top=False)          # held bass = voice 1, notes moving above it = voice 2
lh1, lh2 = clip(lh1, lh=True), clip(lh2, inner=True, lh=True)
rh1, rh2 = stop_at_step(rh1, rh2)
lh1, lh2 = stop_at_step(lh1, lh2)
print("RH voice2 events:", len(rh2), "LH voice2 events:", len(lh2))

# ------------------------------------------------------------------ keys
def auto_keys():
    """Key per 8-bar window (step 4 bars), smoothed; a change must hold for 2+ windows."""
    from music21 import analysis
    gl = sorted(ev); end = gl[-1][0]; wins = []
    for b0 in range(0, bar_index(end) + 1, 4):
        st = stream.Stream()
        for on, off, p in gl:
            if bar_start(b0) <= on < bar_start(b0 + 8):
                n_ = note.Note(p); n_.quarterLength = max(0.25, min(off - on, 4)); st.insert(on, n_)
        if len(st.notes) >= 12: wins.append((b0, st.analyze("key")))
    if not wins: return [(1, key.Key("C"))]
    out = [(1, wins[0][1])]
    for i in range(1, len(wins) - 1):
        k_ = wins[i][1]
        if k_.tonicPitchNameWithCase != out[-1][1].tonicPitchNameWithCase and \
           wins[i + 1][1].tonicPitchNameWithCase == k_.tonicPitchNameWithCase:
            # place the change at the first bar of the window that uses the new key's accidentals
            sig = set(p_.pitchClass for p_ in k_.pitches) - set(p_.pitchClass for p_ in out[-1][1].pitches)
            bar_ = wins[i][0] + 1
            for on, _, p in gl:
                if on >= bar_start(max(0, wins[i][0] - 4)) and p % 12 in sig:
                    bar_ = bar_index(on) + 1; break
            # relative keys (Ab major / F minor) share a signature: nothing to print, keep the first
            if bar_ > out[-1][0] and k_.sharps != out[-1][1].sharps: out.append((bar_, k_))
    return out
if cfg.get("keys"):
    KEYS = [(int(b_), key.Key(k_)) for b_, k_ in cfg["keys"]]
else:
    KEYS = auto_keys()
print("keys:", [(b_, k_.name) for b_, k_ in KEYS])
def key_at_q(q):
    k_ = KEYS[0][1]
    for b_, kk in KEYS:
        if q >= bar_start(b_ - 1): k_ = kk
    return k_

# ------------------------------------------------------------------ build music21
def mk(ps, d):
    el = note.Note(ps[0]) if len(ps) == 1 else chord.Chord(ps)
    el.duration = duration.Duration(d)
    for pt in el.pitches:
        if pt.accidental is not None and pt.accidental.alter == 0: pt.accidental = None
    return el

total = max([on + d for on, _, d in rh1 + rh2 + lh1 + lh2])
nbars = bar_index(total - F(1, 1000)) + 1
def plain(d):
    """one printable note value: plain or dotted, or a single triplet value"""
    du = duration.Duration(d)
    if du.type in ("complex", "inexpressible", "zero"): return False
    return all(t.numberNotesActual == 3 and t.numberNotesNormal == 2 for t in du.tuplets) and len(du.tuplets) <= 1

def pieces(on, d):
    """(start, length) in beats. A value no single note can show (8th + triplet 8th, crossing into a
    triplet beat) is split at beat boundaries and tied, as engravers do, instead of a nested tuplet."""
    # a note starting off the beat and lasting more than 1½ beats hides the beat: split it there and tie
    if plain(d * S) and not (F(on).denominator != 1 and d > F(3, 2)): return [(on, d)]
    # finish the current beat, then take the longest single value that ends on a beat (or the end)
    # and stays in the bar: E2 held 4½ beats = whole + tied 8th, not four tied quarters + an 8th.
    # In 4/4 a note from beat 2 may not reach past beat 3 (keeps the middle of the bar visible).
    out, a, end = [], on, on + d
    while a < end:
        if a.denominator != 1:
            b = min(end, F(floor(a)) + 1)
        else:
            lim = min(end, F(bar_start(bar_index(a) + 1)))
            if bar_len(bar_index(a)) == 4 and not COMPOUND and pos_in_bar(a) == 1: lim = min(lim, a + 2)
            b = a + 1 if lim - a >= 1 else lim
            for c in [lim] + [F(x) for x in range(floor(lim), int(a) + 1, -1)]:
                if c > a and plain((c - a) * S): b = c; break
        out.append((a, b - a)); a = b
    return out

def flat_part(seq):
    p = stream.Part()
    for on, ps, d in seq:
        parts_ = pieces(F(on), F(d))
        for j, (a, l) in enumerate(parts_):
            el = mk(ps, l * S)
            if j == 0 and len(ps) > 1 and F(on) in ROLL_Q:   # the line only where this hand's own notes roll (>= 0.15 s)
                st_ = [ROLL_Q[F(on)][p] for p in ps if p in ROLL_Q[F(on)]]
                if len(st_) > 1 and max(st_) - min(st_) >= 0.15: el.expressions.append(expressions.ArpeggioMark())
            if len(parts_) > 1: el.tie = tie.Tie("start" if j == 0 else "stop" if j == len(parts_) - 1 else "continue")
            p.insert(a * S, el)
    # rests: fill gaps beat by beat, so a rest never needs an odd value either
    ends = sorted((F(on), F(on) + F(d)) for on, ps, d in seq)
    cur = F(0)
    for a, b in ends + [(F(bar_start(nbars)), F(bar_start(nbars)))]:
        if a > cur:
            for ra, rl in pieces(cur, a - cur) if not plain((a - cur) * S) else [(cur, a - cur)]:
                # within one beat a gap can still be odd (e.g. 1/3 + 1/4): leave those to music21
                p.insert(ra * S, note.Rest(quarterLength=rl * S))
        cur = max(cur, b)
    p.insert(0, meter.TimeSignature(TS_STR or (f"{BPB * 3}/8" if COMPOUND else f"{BPB}/4")))
    for i_ in range(1, nbars):     # meter changes for "bar_beats" bars, and back
        if bar_len(i_) != bar_len(i_ - 1):
            p.insert(bar_start(i_) * S, meter.TimeSignature(f"{bar_len(i_) * 3}/8" if COMPOUND else f"{bar_len(i_)}/4"))
    for b_, k_ in KEYS: p.insert(bar_start(b_ - 1) * S, copy.deepcopy(k_))
    p.makeRests(fillGaps=True, inPlace=True, refStreamOrTimeRange=(0, bar_start(nbars) * S))
    m = p.makeMeasures(); m.makeTies(inPlace=True)
    return m

def _chord_tones_at(beat):
    # pitch names of the chord symbol sounding at this beat (chromatic notes follow the chord: D# in B, E# in C#+)
    fig = None
    for o, f in chords:
        if o <= beat + 1e-6: fig = f
        else: break
    if not fig: return set()
    try:
        return {p.name for p in harmony.ChordSymbol(fig).pitches}
    except Exception:
        return set()

def respell(prt):
    for el in prt.recurse().notes:
        ks = el.getContextByClass(key.Key)
        names = [x.name for x in ks.pitches]
        tones = None
        for pt in el.pitches:
            # a key note borrowed into a chromatic chord takes the chord's spelling (D major's C# under a
            # Db chord is Db: Joy to the World interlude, Bb-C-Db-Eb-F-G)
            if pt.name in names and pt.accidental is not None and pt.accidental.alter != 0:
                if tones is None: tones = _chord_tones_at(float(el.getOffsetInHierarchy(prt)) / float(S))
                same = [t for t in tones if t != pt.name and pitch.Pitch(t).pitchClass == pt.pitchClass]
                if tones and pt.name not in tones and same:
                    m_ = pt.midi; pt.name = same[0]
                    pt.octave += (m_ - pt.midi) // 12
                    continue
            if pt.name not in names:
                if tones is None: tones = _chord_tones_at(float(el.getOffsetInHierarchy(prt)) / float(S))
                same = [t for t in tones if t != pt.name and pitch.Pitch(t).pitchClass == pt.pitchClass]
                if pt.name not in tones and same:   # e.g. F -> E# (getEnharmonic alone would give G--)
                    m_ = pt.midi; pt.name = same[0]
                    pt.octave += (m_ - pt.midi) // 12
                    continue
                # a sharp key spells its remaining chromatic notes with sharps (D# not E-flat in G or A major)
                if pt.name not in tones and ks.sharps > 0 and pt.accidental is not None and pt.accidental.alter == -1:
                    pt.getEnharmonic(inPlace=True); continue
                # a chromatic natural rising a semitone in its voice to the key's sharp of the same letter
                # (F -> F# in A major) is that letter's lower neighbour: E# -> F#, as in a leading note
                if pt.name not in tones and ks.sharps > 0 and (pt.accidental is None or pt.accidental.alter == 0) \
                        and pt.name + "#" in names:
                    nx = el.next("GeneralNote", activeSiteOnly=True)
                    while nx is not None and nx.isRest: nx = nx.next("GeneralNote", activeSiteOnly=True)
                    pv = el.previous("GeneralNote", activeSiteOnly=True)
                    while pv is not None and pv.isRest: pv = pv.previous("GeneralNote", activeSiteOnly=True)
                    low_step = {"F": "E", "C": "B"}.get(pt.step)
                    # not after the same letter (B B# C# reads worse than B C C#)
                    if pv is not None and any(q.step == low_step for q in pv.pitches): nx = None
                    if nx is not None and any(q.midi == pt.midi + 1 and q.name == pt.name + "#" for q in nx.pitches):
                        m_ = pt.midi
                        pt.name = {"F": "E#", "C": "B#"}.get(pt.name, pt.name)
                        pt.octave += (m_ - pt.midi) // 12
                        continue
            if pt.accidental is not None and pt.accidental.alter != 0 and pt.name not in names:
                alt = pt.getEnharmonic()
                if alt.name in names: pt.getEnharmonic(inPlace=True)

def combine(m1, m2, cl, stem1, stem2):
    part = stream.PartStaff()
    ms1 = list(m1.getElementsByClass("Measure")); ms2 = list(m2.getElementsByClass("Measure")) if m2 else []
    for i, a in enumerate(ms1):
        b = ms2[i] if i < len(ms2) else None
        meas = stream.Measure(number=i + 1)
        for el in a.getElementsByClass(["TimeSignature", "KeySignature"]):
            meas.insert(0, copy.deepcopy(el))
        if i == 0: meas.insert(0, cl)
        if b is not None and any(True for _ in b.notes):
            v1, v2 = stream.Voice(id="1"), stream.Voice(id="2")
            for el in a.notesAndRests:
                e = copy.deepcopy(el)
                if not e.isRest: e.stemDirection = stem1
                v1.insert(el.offset, e)
            for el in b.notesAndRests:
                e = copy.deepcopy(el)
                if e.isRest: e.style.hideObjectOnPrint = True
                else: e.stemDirection = stem2
                v2.insert(el.offset, e)
            meas.insert(0, v1); meas.insert(0, v2)
        else:
            for el in a.notesAndRests: meas.insert(el.offset, copy.deepcopy(el))
        part.append(meas)
    respell(part)
    part.makeAccidentals(inPlace=True, overrideStatus=True, cautionaryNotImmediateRepeat=False)
    time_order_accidentals(part)
    # every triplet group needs its bracket marked (music21 only marks some), or the "3" isn't printed
    from music21.stream import makeNotation as _mn
    for meas in part.getElementsByClass("Measure"):
        for cont in [meas] + list(meas.getElementsByClass(stream.Voice)):
            if any(n_.duration.tuplets for n_ in cont.notesAndRests):
                for n_ in cont.notesAndRests:
                    for t_ in n_.duration.tuplets: t_.type = None
                _mn.makeTupletBrackets(cont, inPlace=True)
    return part

# ------------------------------------------------------------------ chord symbols
allev = [(on, off, p) for on, off, p in RH + LH]
NB = bar_start(nbars)
SHARP_NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'B-', 'B']
FLAT_NAMES = ['C', 'D-', 'D', 'E-', 'E', 'F', 'G-', 'G', 'A-', 'A', 'B-', 'B']
def names_at(q): return FLAT_NAMES if key_at_q(q).sharps < 0 else SHARP_NAMES
TYPES = {'': (0, 4, 7), 'm': (0, 3, 7), '7': (0, 4, 7, 10), 'maj7': (0, 4, 7, 11), 'm7': (0, 3, 7, 10),
         'sus4': (0, 5, 7), 'sus2': (0, 2, 7), 'add9': (0, 2, 4, 7), 'dim': (0, 3, 6),
         'm7b5': (0, 3, 6, 10), 'dim7': (0, 3, 6, 9), '+': (0, 4, 8), '7sus4': (0, 5, 7, 10)}
CPLX = {'': 0, 'm': 0, '7': .08, 'maj7': .12, 'm7': .08, 'sus4': .1, 'sus2': .16, 'add9': .16, 'dim': .2,
        'm7b5': .12, 'dim7': .16, '+': .2, '7sus4': .14}
# triad family of each type, for the diatonic prior
FAM = {'': '', 'm': 'm', '7': '', 'maj7': '', 'm7': 'm', 'sus4': '', 'sus2': '', 'add9': '', 'dim': 'dim',
       'm7b5': 'dim', 'dim7': 'dim', '+': '+', '7sus4': ''}
_dia_cache = {}
def diatonic_at(q):
    """(root pc, quality) of the triads on each scale degree; minor keys also get major V."""
    k_ = key_at_q(q)
    if k_.name in _dia_cache: return _dia_cache[k_.name]
    sc = [p_.pitchClass for p_ in k_.getScale().getPitches()[:7]]
    out = set()
    for i in range(7):
        r_, t3, t5 = sc[i], sc[(i + 2) % 7], sc[(i + 4) % 7]
        third, fifth = (t3 - r_) % 12, (t5 - r_) % 12
        out.add((r_, '' if third == 4 and fifth == 7 else 'm' if third == 3 and fifth == 7 else 'dim'))
    if k_.mode == "minor": out.add((sc[4], ''))
    _dia_cache[k_.name] = out
    return out
cands = [(r, t) for r in range(12) for t in TYPES]
W = np.zeros((NB, 12)); bass = [None] * NB
tops = {}
for on, off, p in RH: tops[on] = max(tops.get(on, 0), p)
for on, off, p in allev:
    b0 = floor(on)
    mel = 0.45 if (p >= 60 and tops.get(on) == p) else 1.0
    for b in range(max(0, b0), min(NB, ceil(off))):
        ov = float(min(off, b + 1) - max(on, b))
        if ov > 0: W[b, p % 12] += mel * ov * (1.5 if b == b0 else 1.0) * (1.3 if p < 55 else 1.0)
struck = [False] * NB
for b in range(NB):
    # the bass: a low note struck in this beat (jazz/pop left hands state the root on the beat and
    # leave it out of the upper voicing), else the lowest note still sounding
    hit = [p for on, off, p in LH if b - 0.1 <= on < b + 0.5 and p < 52]
    sounding = [p for on, off, p in LH if on <= b + 0.5 and off > b + 0.01]
    if hit: bass[b] = min(hit) % 12; struck[b] = True
    elif sounding: bass[b] = min(sounding) % 12
def emis(b, r, t):
    tot = W[b].sum()
    if tot < 1e-6: return 0.0
    tones = {(r + i) % 12 for i in TYPES[t]}
    inw = sum(W[b, pc] for pc in tones); e = (inw - 0.8 * (tot - inw)) / tot - CPLX[t]
    # every chord tone should actually be present for 4-note / colour chords
    e -= 0.15 * sum(1 for pc in tones if W[b, pc] < 0.08 * tot)
    bb = bass[b]
    if bb is not None:
        if struck[b]: e += 0.5 if bb == r else (0.0 if bb in tones else -0.35)
        else: e += 0.3 if bb == r else (0.08 if bb in tones else -0.2)
    if (r, FAM[t]) in diatonic_at(b): e += 0.12
    return e
nc = len(cands); V = np.full((NB, nc), -1e9); Bk = np.zeros((NB, nc), int)
EM = np.array([[emis(b, r, t) for r, t in cands] for b in range(NB)])
# a chord is heard over its half bar, not one beat: a sus4 or passing tone on beat 3 that resolves on
# beat 4 is still one dominant chord. Pool each beat's evidence with the other beat(s) of its half bar.
if BPB % 2 == 0 and not COMPOUND:
    hb = BPB // 2
    EP = EM.copy()
    for b in range(NB):
        bi_ = bar_index(b); hb_ = bar_len(bi_) // 2 if bar_len(bi_) >= 4 else bar_len(bi_)
        h0 = bar_start(bi_) + ((b - bar_start(bi_)) // hb_) * hb_
        others = [x for x in range(h0, min(h0 + hb_, NB)) if x != b]
        if others: EP[b] = EM[b] + 0.7 * EM[others].mean(axis=0)
    EM = EP
# root motion up a fourth (ii-V, V-I) is the commonest progression in tonal and jazz harmony
ROOTS = np.array([r for r, t in cands])
FOURTH = ((ROOTS[None, :] - ROOTS[:, None]) % 12 == 5) * 0.15     # [prev, next]
V[0] = EM[0]
for b in range(1, NB):
    E = EM[b]
    # chords change on the strong beats: 1, then the middle of the bar (beat 3 in 4/4), rarely between
    _pb, _lb = pos_in_bar(b), bar_len(bar_index(b))
    pen = 0.3 if _pb == 0 else (0.4 if _lb % 2 == 0 and _pb == _lb // 2 else 0.8)
    mv = V[b - 1][:, None] + FOURTH - pen                 # moving from any chord to each chord
    best_prev = mv.argmax(axis=0)
    for c in range(nc):
        stay = V[b - 1, c]; move = mv[best_prev[c], c]
        if stay >= move: V[b, c] = stay + E[c]; Bk[b, c] = c
        else: V[b, c] = move + E[c]; Bk[b, c] = best_prev[c]
c = int(V[-1].argmax()); path = [0] * NB
for b in range(NB - 1, -1, -1): path[b] = c; c = Bk[b, c]
# drop one-beat chromatic chords (passing harmonies): hold the previous chord instead
runs = []
for b in range(NB):
    if runs and runs[-1][2] == path[b]: runs[-1][1] = b + 1
    else: runs.append([b, b + 1, path[b]])
for k, (a, z, c) in enumerate(runs):
    r, t = cands[c]
    if z - a == 1 and (r, FAM[t]) not in diatonic_at(a) and k > 0:
        for b in range(a, z): path[b] = runs[k - 1][2]
        runs[k][2] = runs[k - 1][2]
# a major chord resolving up a fourth whose flat 7th is actually played is a dominant: write it as 7
runs = []
for b in range(NB):
    if runs and runs[-1][2] == path[b]: runs[-1][1] = b + 1
    else: runs.append([b, b + 1, path[b]])
for k in range(len(runs) - 1):
    a, z, c = runs[k]; r, t = cands[c]; r2 = cands[runs[k + 1][2]][0]
    if t in ('', 'add9', 'sus4') and (r2 - r) % 12 == 5:
        tot = W[a:z].sum(); sev = W[a:z, (r + 10) % 12].sum()
        if tot > 0 and sev >= 0.04 * tot:
            c7 = cands.index((r, '7sus4' if t == 'sus4' else '7'))
            for b in range(a, z): path[b] = c7
chords = []  # (offset, figure)
prev = None
for b in range(NB):
    if W[b].sum() < 1e-6: continue
    r, t = cands[path[b]]
    tones = {(r + i) % 12 for i in TYPES[t]}
    NAMES = names_at(b)
    fig = NAMES[r] + t
    if bass[b] is not None and bass[b] != r and bass[b] in tones and pos_in_bar(b) == 0 :
        if t in ('add9', 'sus2') and (bass[b] - r) % 12 == 2: fig = NAMES[r]
        fig += '/' + NAMES[bass[b]]
    elif prev and prev.split('/')[0] == fig and pos_in_bar(b) != 0:
        fig = prev
    if fig != prev:
        chords.append((b, fig)); prev = fig
# chord names set by hand (or by enrich_chords.py): {"bar.beat": "E-13"} replaces / adds the symbol there
for k_, fig_ in cfg.get("chord_names", {}).items():
    b_, bt_ = k_.split(".", 1) if "." in k_ else (k_, "1")
    off_ = bar_start(int(b_) - 1) + float(bt_) - 1
    off_ = int(off_) if float(off_).is_integer() else off_
    chords = [(o, f) for o, f in chords if abs(o - off_) > 1e-6] + ([(off_, fig_)] if fig_ else [])   # "" removes a symbol
chords.sort(key=lambda x: x[0])
# a detected symbol restating a named chord's root within its half bar is redundant: drop it
if cfg.get("chord_names"):
    _named = {bar_start(int(k.split(".", 1)[0]) - 1) + float(k.split(".", 1)[1] if "." in k else 1) - 1 for k in cfg["chord_names"]}
    _keep = []
    for o, f in chords:
        prev = _keep[-1] if _keep else None
        # (never a symbol named by hand itself: A(add9) -> Am/D, E9/B -> E7sus4 share a root on purpose)
        if prev and not any(abs(o - x) < 1e-6 for x in _named) and any(abs(prev[0] - x) < 1e-6 for x in _named) and o - prev[0] < BPB and            f.split("/")[0][:2].rstrip("m7Mdasu+(1234569") == prev[1].split("/")[0][:2].rstrip("m7Mdasu+(1234569"):
            continue
        _keep.append((o, f))
    chords = _keep
print("chord symbols:", len(chords))

# ------------------------------------------------------------------ assemble as one piano part (2 staves)
pr = combine(flat_part(rh1), flat_part(rh2) if rh2 else None, clef.TrebleClef(), "up", "down")
pl = combine(flat_part(lh1), flat_part(lh2) if lh2 else None, clef.BassClef(), "down" if lh2 else None, "up")
# left hand: switch to treble clef where it sits well above middle C (avoids ledger-line stacks)
cur = "bass"
for m_ in pl.getElementsByClass("Measure"):
    ps_ = [pt.midi for n_ in m_.recurse().notes for pt in n_.pitches]
    if not ps_: continue
    # pick the clef with fewer ledger lines in this bar; a change to treble must save at least 3, back to bass 2 (Amazing Grace
    # bar 24: F3 then D4 F4 A4 climbing 4 ledger lines above the bass staff reads better in treble)
    dn_ = [pt.diatonicNoteNum for n_ in m_.recurse().notes for pt in n_.pitches]
    def _ledgers(lo, hi): return sum(max(0, (d - hi) // 2) + max(0, (lo - d) // 2) for d in dn_)
    _b = _ledgers(pitch.Pitch("G2").diatonicNoteNum, pitch.Pitch("A3").diatonicNoteNum)
    _t = _ledgers(pitch.Pitch("E4").diatonicNoteNum, pitch.Pitch("F5").diatonicNoteNum)
    want = cur
    if cur == "bass" and _b - _t >= 3: want = "treble"
    elif cur == "treble" and _t - _b >= 2: want = "bass"
    if want != cur:
        # change at the half bar when only the second half needs it (Joy to the World bar 24: a low E3 held
        # for two beats, then the hand climbs to E4-B4; a clef at the barline put E3 on 4 ledger lines)
        half_ = float(m_.barDuration.quarterLength) / 2
        first_ = [pt.diatonicNoteNum for n_ in m_.recurse().notes if float(n_.getOffsetInHierarchy(m_)) < half_ for pt in n_.pitches]
        def _led1(lo, hi): return sum(max(0, (d - hi) // 2) + max(0, (lo - d) // 2) for d in first_)
        _fb = _led1(pitch.Pitch("G2").diatonicNoteNum, pitch.Pitch("A3").diatonicNoteNum)
        _ft = _led1(pitch.Pitch("E4").diatonicNoteNum, pitch.Pitch("F5").diatonicNoteNum)
        at_ = half_ if first_ and ((_ft - _fb) if want == "treble" else (_fb - _ft)) >= 2 else 0
        for c_ in list(m_.getElementsByClass(clef.Clef)): m_.remove(c_)
        m_.insert(at_, clef.TrebleClef() if want == "treble" else clef.BassClef())
        cur = want
# right hand: 8va over passages that climb far above the staff (no stacks of 5+ ledger lines).
# A run of consecutive RH onsets whose lowest note is A5 or higher and which reaches G6 gets an 8va.
from music21 import spanner as _sp
_evs = sorted(((float(n_.getOffsetInHierarchy(pr)), n_) for n_ in pr.recurse().notes), key=lambda e: e[0])
_run = []
def _close(run):
    if len(run) >= 2 and max(pt.midi for n_ in run for pt in n_.pitches) >= 91:
        pr.insert(0, _sp.Ottava(run, type="8va", transposing=False))   # notes stay at sounding pitch
for _o, n_ in _evs:
    if min(pt.midi for pt in n_.pitches) >= 81: _run.append(n_)
    else: _close(_run); _run = []
_close(_run)
rms = list(pr.getElementsByClass("Measure")); lms = list(pl.getElementsByClass("Measure"))
# grace notes: {"91.1": ["D4", "C4"]} puts these before the RH note on bar 91 beat 1 (a quick turn
# played into a note: Draw Me Nearer bar 90-91, D4 C4 0.11 s apart before B3, which the 16th grid
# printed as a D4+C4 chord). Remove the played notes with "edits" so they aren't also notated.
for k_, ps_ in cfg.get("grace_notes", {}).items():
    b_, bt_ = (k_.split(".", 1) + ["1"])[:2]   # "5.4.5" = bar 5, beat 4.5
    m_ = rms[int(b_) - 1]; o_ = (float(bt_) - 1) * float(S)
    cont = next((c for c in [m_] + list(m_.getElementsByClass(stream.Voice))
                 if any(abs(float(n_.offset) - o_) < 1e-6 for n_ in c.notes)), None)
    if cont is None: print("grace notes: no RH note at", k_); continue
    for p_ in ps_:
        g_ = note.Note(p_).getGrace()   # one crushed note: slashed 8th (acciaccatura); a group: 16ths
        g_.duration.slash = len(ps_) == 1; g_.duration.type = "eighth" if len(ps_) == 1 else "16th"
        cont.insert(o_, g_)
    print("grace notes at", k_, ps_)
for off, fig in chords:
    mi = bar_index(off); o = off - bar_start(mi)
    if mi < len(rms):
        cs = harmony.ChordSymbol(fig)
        cs.writeAsChord = False
        rms[mi].insert(o * S, cs)
sections = cfg.get("sections", {})
for barno, label in sections.items():
    i = int(barno) - 1
    if i < len(rms):
        rms[i].insert(0, expressions.RehearsalMark(label))
        if i > 0:
            rms[i - 1].rightBarline = bar.Barline("light-light"); lms[i - 1].rightBarline = bar.Barline("light-light")
bpm = cfg.get("tempo_bpm") or int(round(60.0 / np.median(dts)))
tempo_text = cfg.get("tempo_text", "")
# show the tempo per quarter (or dotted quarter in compound time), as printed music does
_ref = F(3, 2) if COMPOUND else F(1)
mm = m21tempo.MetronomeMark(text=tempo_text or None, number=int(round(bpm * S / _ref)) if not cfg.get("tempo_bpm") else bpm,
                            referent=duration.Duration(float(_ref)))
mm.placement = "above"
rms[0].insert(0, mm)
rms[-1].rightBarline = bar.Barline("final"); lms[-1].rightBarline = bar.Barline("final")
# a first bar that starts with whole beats of rest in both staves is a pickup (anacrusis): print it
# short, as published music does, instead of a full bar opening with rests
def _pickup(ms):
    starts = [float(n_.getOffsetInHierarchy(m_)) for m_ in ms for n_ in m_.recurse().notes]
    if not starts: return 0
    lead = min(starts); beat = float(S)
    lead = floor(lead / beat + 1e-6) * beat
    return lead if beat - 1e-6 <= lead < BPB * beat - 1e-6 else 0
_lead = _pickup([rms[0], lms[0]])
if _lead:
    for m_ in (rms[0], lms[0]):
        for cont in [m_] + list(m_.getElementsByClass(stream.Voice)):
            for el in list(cont.elements):
                if isinstance(el, stream.Voice): continue
                o_ = float(el.offset)
                if isinstance(el, (note.GeneralNote, harmony.ChordSymbol)):
                    if o_ < _lead - 1e-6:
                        if el.isRest: cont.remove(el)
                        continue
                    cont.coreSetElementOffset(el, o_ - _lead)
            cont.coreElementsChanged()
        m_.paddingLeft = _lead
        if m_.rightBarline is not None and m_.rightBarline.type == "double": m_.rightBarline = None   # no double bar after a pickup
    print("pickup bar:", _lead / float(S), "beats")
for p_ in (pr, pl): p_.partName = ""; p_.partAbbreviation = ""
# a piece ending on one held chord (struck on beat 1 of the last bar, nothing after) gets a fermata
_last = [list(p_.getElementsByClass("Measure"))[-1] for p_ in (pr, pl)]
_lastn = [n_ for m_ in _last for n_ in m_.recurse().notes if not isinstance(n_, harmony.ChordSymbol)]
# (or on a later beat, held to the end of the bar: a final chord on beat 3 of a 4/4 bar, Joy to the World)
_lo = max((float(n_.offset) for n_ in _lastn), default=0)
_bard = float(_last[0].barDuration.quarterLength)
_fin = [n_ for n_ in _lastn if float(n_.offset) == _lo]
if _lastn and (_lo == 0 or (all(abs(float(n_.offset) + float(n_.quarterLength) - _bard) < 1e-6 for n_ in _fin) and _bard - _lo >= float(S))):
    for j_, m_ in enumerate(_last):
        ns_ = [n_ for n_ in m_.recurse().notes if float(n_.offset) == _lo and not isinstance(n_, harmony.ChordSymbol)]
        if ns_:
            f_ = expressions.Fermata(); f_.type = "upright" if j_ == 0 else "inverted"
            el_ = max(ns_, key=lambda n_: max(p.midi for p in n_.pitches)) if j_ == 0 else min(ns_, key=lambda n_: min(p.midi for p in n_.pitches))
            el_.expressions.append(f_)
s = stream.Score()
s.metadata = metadata.Metadata(); s.metadata.title = title
s.insert(0, pr); s.insert(0, pl)
s.insert(0, layout.StaffGroup([pr, pl], name="", symbol="brace", barTogether=True))
s.write("musicxml", fp=out_path)
import re as _re
_x = open(out_path, encoding="utf-8").read()
if tempo_text:
    _x = _re.sub(r'<direction>(\s*<direction-type>\s*<words[^>]*>' + _re.escape(tempo_text) + r'</words>)',
                 r'<direction placement="above">\1', _x)
# Fixed voice numbers per staff (RH 1-2, LH 5-6). music21 numbers voices bar by bar across both staves,
# so the LH inner voice is "3" in a bar where the RH has two voices and "2" where it has one. A tie
# across such a bar line then joins different voices, and Verovio pairs it with a later note
# (seen in The First Noel bar 58→59: a tie drawn across a whole bar, leaving a gap).
def _fix_voices(meas):
    order = {}
    def sub(nm):
        body = nm.group(0)
        st = _re.search(r'<staff>(\d+)</staff>', body); vo = _re.search(r'<voice>(\d+)</voice>', body)
        if not vo: return body
        staff = int(st.group(1)) if st else 1
        seen = order.setdefault(staff, [])
        if vo.group(1) not in seen: seen.append(vo.group(1))
        new = (staff - 1) * 4 + seen.index(vo.group(1)) + 1
        return body.replace(vo.group(0), f'<voice>{new}</voice>', 1)
    return _re.sub(r'<(note|forward)\b.*?</\1>', sub, meas.group(0), flags=_re.S)
_x = _re.sub(r'<measure\b.*?</measure>', _fix_voices, _x, flags=_re.S)
# music21 writes 7sus4 as kind "suspended-fourth-seventh", which is not a MusicXML value: Verovio and
# notation apps then print a plain triad ("D" for D7sus4). Write the valid kind with its printed text.
_x = _x.replace("<kind>suspended-fourth-seventh</kind>", '<kind text="7sus4">suspended-fourth</kind>')
# 8va across two voices: an octave shift applies to notes in document order, and music21 writes the
# stop after the last voice. Notes of voice 1 written after the high passage (Amazing Grace bar 69:
# the E4 F#4 A4 pickup after the held E7) then printed an octave low. In the measure holding the
# stop, close the shift right after the last high note (A5 and up) of each voice and reopen it before
# the high notes of each later voice.
def _fix_ottava(meas):
    body = meas.group(0)
    stops = [d_ for d_ in _re.findall(r'<direction\b.*?</direction>', body, flags=_re.S)
             if _re.search(r'<octave-shift[^>]*type="stop"', d_)]
    if not stops: return body
    stop_d = stops[0]
    start_d = stop_d.replace('type="stop"', 'type="down"')
    body = body.replace(stop_d, "", 1)
    segs = _re.split(r'(<backup>.*?</backup>)', body, flags=_re.S)   # one segment per voice
    def high(n_):
        st = _re.search(r'<step>(\w)</step>(?:\s*<alter>(-?\d+)</alter>)?\s*<octave>(\d)</octave>', n_)
        if not st: return False
        m_ = pretty_midi.note_name_to_number(st.group(1) + st.group(3)) + int(st.group(2) or 0)
        return m_ >= 81
    # Preferred: reorder the voices (each spans the whole bar, so their order in the file is free) so
    # the voices holding only high notes come first, then the one voice that goes on to low notes,
    # with a single stop after its last high note: one 8va bracket, as engravers draw it.
    backs = segs[1::2]
    if len(set(_re.sub(r'\s', '', b_) for b_ in backs)) <= 1 and len(segs) > 1:
        fn = segs[0].find("<note")
        header, vs = (segs[0][:fn], [segs[0][fn:]] + segs[2::2]) if fn >= 0 else (None, None)
        tail = ""
        if vs:   # what follows the last voice's notes (barline, </measure>) stays at the end
            ends_ = [m_.end() for m_ in _re.finditer(r'</note>|</forward>', vs[-1])]
            if ends_: tail = vs[-1][ends_[-1]:]; vs[-1] = vs[-1][:ends_[-1]]
            else: header = None
        if header is not None:
            def staff_of(v_):
                m_ = _re.search(r'<staff>(\d+)</staff>', v_); return int(m_.group(1)) if m_ else 1
            A, D, N, other = [], [], [], []
            for v_ in vs:
                if staff_of(v_) != 1: other.append(v_); continue
                ns_ = [n_.group(0) for n_ in _re.finditer(r'<note\b.*?</note>', v_, flags=_re.S)
                       if "<rest" not in n_.group(0)]
                hs_ = [i for i, n_ in enumerate(ns_) if high(n_)]
                if not hs_: N.append(v_)
                elif any(not high(n_) for n_ in ns_[hs_[-1] + 1:]): D.append(v_)
                else: A.append(v_)
            if len(D) <= 1 and (A or D):
                if D:
                    v_ = D[0]; last = list(_re.finditer(r'<note\b.*?</note>', v_, flags=_re.S))
                    z_ = [n_ for n_ in last if high(n_.group(0))][-1].end()
                    D = [v_[:z_] + stop_d + v_[z_:]]
                else:
                    A[-1] = A[-1] + stop_d
                order = A + D + N + other
                return header + backs[0].join(order) + tail
    # fallback: close after each voice's high notes and reopen before the next voice's
    out, first = [], True
    for sg in segs:
        if sg.startswith("<backup>"): out.append(sg); continue
        notes_ = list(_re.finditer(r'<note\b.*?</note>', sg, flags=_re.S))
        his = [n_ for n_ in notes_ if high(n_.group(0))]
        if not his: out.append(sg); continue
        a_, z_ = his[0].start(), his[-1].end()
        pre = "" if first else start_d          # the first voice is still inside the shift
        sg = sg[:a_] + pre + sg[a_:z_] + stop_d + sg[z_:]
        out.append(sg); first = False
    return "".join(out) if not first else body.replace("</measure>", stop_d + "</measure>")
_x = _re.sub(r'<measure\b.*?</measure>', _fix_ottava, _x, flags=_re.S)
# printed bar numbers: a pickup is bar 0 and the first full bar is bar 1, as publishers number them.
# (piece.json keys — sections, chord_names, hand_split — keep the build's numbering, pickup = 1.)
if _lead:
    _x = _re.sub(r'<measure (?:implicit="\w+" )?number="(\d+)"', lambda m_: ('<measure implicit="yes" number="0"' if m_.group(1) == "1"
                 else f'<measure implicit="no" number="{int(m_.group(1)) - 1}"'), _x)
    print("printed bar numbers start from the first full bar (pickup = bar 0); piece.json keys are unchanged")
open(out_path, "w", encoding="utf-8").write(_x)
print("bars:", nbars, "wrote", out_path)
# the notes as notated, mapped back to recording time: verify.py compares them with the audio
tm = pretty_midi.PrettyMIDI()
for nm_, seqs in (("RH", (rh1, rh2)), ("LH", (lh1, lh2))):
    inst = pretty_midi.Instrument(0, name=nm_)
    for seq in seqs:
        for on, ps, d in seq:
            t0, t1 = to_t(on + first_bar), to_t(on + d + first_bar)
            for p in ps: inst.notes.append(pretty_midi.Note(80, int(p), t0, max(t1, t0 + 0.05)))
    tm.instruments.append(inst)
tm.write(out_path + ".timed.mid")
# bars where the beat tracker skipped or merged beats (fermatas, free time): rhythm there is a best guess
unsure = sorted({bar_index(M[i + 1] - first_bar) + 1 for i, k in enumerate(ks) if k == 0} |
                {bar_index(m_ - first_bar) + 1 for m_ in unfilled})
json.dump({"beats_per_bar": BPB, "meter": TS_STR or (f"{BPB * 3}/8" if COMPOUND else f"{BPB}/4"), "bars": nbars, "bar_starts": [float(bar_start(b_)) for b_ in range(nbars + 1)],
           "tempo_bpm": bpm, "chords": chords, "keys": [[b_, k_.tonicPitchNameWithCase] for b_, k_ in KEYS],
           "bar_times": [round(to_t(bar_start(b_) + first_bar), 3) for b_ in range(nbars + 1)],
           "uncertain_bars": [b_ for b_ in unsure if 1 <= b_ <= nbars],
           "triplet_bars": sorted({bar_index(b_ - first_bar) + 1 for b_ in (TRIPB or []) if b_ - first_bar >= 0})},
          open(out_path + ".json", "w"), indent=1)
