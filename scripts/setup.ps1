# One-time setup: Python 3.12 venv with every model and tool the skill uses.
# Usage: powershell -ExecutionPolicy Bypass -File setup.ps1 [-Root "$HOME\.piano-transcription"]
param([string]$Root = "$HOME\.piano-transcription")
$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force $Root | Out-Null
if (-not (Test-Path "$Root\venv")) { & py -3.12 -m venv "$Root\venv" }
$P = "$Root\venv\Scripts\python.exe"
& $P -m pip install -q --upgrade pip
# transkun pulls a CPU build of torch; install it first, then (optionally) swap in a CUDA build.
# transkun imports pkg_resources, which setuptools 81+ no longer ships: pin it.
& $P -m pip install -q "setuptools<81" "yt-dlp[default]" imageio-ffmpeg transkun piano_transcription_inference audioread `
    "https://github.com/CPJKU/beat_this/archive/main.zip" music21 pretty_midi librosa soundfile verovio pymupdf
$ck = "$Root\bytedance_note_F1=0.9677_pedal_F1=0.9186.pth"
if (-not (Test-Path $ck)) {
  curl.exe -sL -o $ck "https://zenodo.org/record/4034264/files/CRNN_note_F1%3D0.9677_pedal_F1%3D0.9186.pth?download=1"
}
# check the transkun command really runs (imports succeeding is not enough)
& "$Root\venv\Scripts\transkun.exe" --help | Out-Null
if ($LASTEXITCODE) { throw "transkun does not run (try: pip install 'setuptools<81')" }
& $P -c "import transkun, beat_this, piano_transcription_inference, music21, verovio, soundfile; print('setup ok')"
