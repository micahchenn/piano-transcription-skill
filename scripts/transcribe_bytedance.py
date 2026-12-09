"""Second transcription model (ByteDance high-resolution piano, Kong et al.).
Usage: python transcribe_bytedance.py <audio.wav> <out.mid> <checkpoint.pth>
Checkpoint: https://zenodo.org/record/4034264/files/CRNN_note_F1%3D0.9677_pedal_F1%3D0.9186.pth?download=1
(the package's own downloader calls wget, which Windows lacks: download it with curl and pass the path)."""
import sys, librosa, torch
from piano_transcription_inference import PianoTranscription, sample_rate
audio, _ = librosa.load(sys.argv[1], sr=sample_rate, mono=True)   # librosa: no ffmpeg/audioread needed for wav
dev = "cuda" if torch.cuda.is_available() else "cpu"
PianoTranscription(device=dev, checkpoint_path=sys.argv[3]).transcribe(audio, sys.argv[2])
