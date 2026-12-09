"""Grade chord symbols against a reference edition: per half bar, is the root right, and the quality family
(maj/min/7/m7b5/dim/aug/sus)? Reference file: {"1": ["Abmaj7", "Fm7"], "2": ["Bbm7", "Eb7"], "17": ["Dbmaj7"], ...}
(one chord = whole bar). Usage: python grade_chords.py score.musicxml.json ref_chords.json"""


import sys, json, re
info = json.load(open(sys.argv[1])); ref = json.load(open(sys.argv[2])); bpb = info["beats_per_bar"]
PC = {"C":0,"D":2,"E":4,"F":5,"G":7,"A":9,"B":11}
def parse(fig):
    fig = fig.replace("-", "b") if re.match(r"^[A-G]-", fig) else fig
    m = re.match(r"^([A-G])([b#]?)(.*?)(?:/.*)?$", fig)
    r = (PC[m.group(1)] + (-1 if m.group(2) == "b" else 1 if m.group(2) == "#" else 0)) % 12
    q = m.group(3)
    fam = ("m7b5" if "m7b5" in q or "ø" in q else "dim" if "dim" in q or "o" in q else "aug" if "+" in q or "aug" in q else
           "sus" if "sus" in q else "m" if q.startswith("m") and not q.startswith("maj") else "7" if q.startswith("7") or q.startswith("9") or q.startswith("13") else "M")
    return r, fam, q
ch = sorted((float(o), f) for o, f in info["chords"])
def at(q):
    cur = None
    for o, f in ch:
        if o <= q + 1e-6: cur = f
    return cur
tot = root = full = 0; bad = []
for b, rc in ref.items():
    b = int(b)
    halves = rc if len(rc) == 2 else rc * 2
    for h, want in enumerate(halves):
        q = (b - 1) * bpb + h * bpb / 2
        got = at(q); tot += 1
        rw, fw, _ = parse(want)
        if got is None: bad.append((b, h + 1, want, "-")); continue
        rg, fg, _ = parse(got)
        if rg == rw: root += 1
        if rg == rw and fg == fw: full += 1
        else: bad.append((b, h + 1, want, got))
    # extra changes inside the bar beyond the reference's
    n_in = len([1 for o, f in ch if (b - 1) * bpb < o < b * bpb and abs(o - ((b - 1) * bpb + bpb / 2)) > 1e-6])
print(f"half-bars: root right {root}/{tot} = {100*root/tot:.0f}%, root+quality right {full}/{tot} = {100*full/tot:.0f}%")
extra = sum(1 for o, f in ch if (o % bpb) not in (0, bpb / 2))
print("chord changes off beats 1/3:", extra, "of", len(ch))
print("wrong:", " ".join(f"{b}.{h}:{w}->{g}" for b, h, w, g in bad))
