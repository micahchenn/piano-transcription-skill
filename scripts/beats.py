"""Beats and downbeats with Beat This! (CPJKU, 2024).  Usage: python beats.py <audio.wav> <beats.npz>"""
import sys, numpy as np, torch
from beat_this.inference import File2Beats
dev = "cuda" if torch.cuda.is_available() else "cpu"
beats, downbeats = File2Beats(checkpoint_path="final0", device=dev, dbn=False)(sys.argv[1])
np.savez(sys.argv[2], beats=beats, downbeats=downbeats)
d = np.diff(beats)
per = [int(np.sum((beats >= a) & (beats < b))) for a, b in zip(downbeats[:-1], downbeats[1:])]
print(f"beats {len(beats)}, downbeats {len(downbeats)}, ~{60 / np.median(d):.0f} bpm, "
      f"beats per bar: {dict(zip(*np.unique(per, return_counts=True)))}")
