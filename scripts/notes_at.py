"""List the notes each MIDI file has between two times, side by side, to judge a flagged bar.
Usage: python notes_at.py <t0> <t1> <a.mid> [<b.mid> ...]      e.g. notes_at.py 61.0 63.5 consensus.mid transkun.mid bytedance.mid
Times are seconds in the recording (verify.py reports them; bar start times are in <score>.json "bar_times")."""
import sys, os, pretty_midi
t0, t1 = float(sys.argv[1]), float(sys.argv[2])
for path in sys.argv[3:]:
    print(f"== {os.path.basename(path)}")
    for inst in pretty_midi.PrettyMIDI(path).instruments:
        for n in sorted(inst.notes, key=lambda n: (n.start, n.pitch)):
            if t0 <= n.start < t1:
                print(f"  {n.start:8.3f}s  {pretty_midi.note_number_to_name(n.pitch):4s}  {n.end - n.start:5.2f}s  "
                      f"vel {n.velocity:3d}  {inst.name}")
