#!/bin/zsh
# Sets Louie up (or repairs him). Safe to run again, for example after moving this folder.
set -e
cd "$(dirname "$0")"
command -v brew >/dev/null || { echo "Install Homebrew first: https://brew.sh"; exit 1; }
for tool in python@3.13 ffmpeg whisper-cpp portaudio; do
  brew list "$tool" >/dev/null 2>&1 || brew install "$tool"
done

rm -rf .venv
"$(brew --prefix)/bin/python3.13" -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

fetch() {  # file, address: downloads once
  [ -s "$1" ] && return
  mkdir -p "$(dirname "$1")"
  echo "Downloading $(basename "$1")…"
  curl -fL --progress-bar -o "$1.part" "$2" && mv "$1.part" "$1"
}
GH=https://github.com
fetch models/kokoro/kokoro-v1.0.onnx $GH/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx
fetch models/kokoro/voices-v1.0.bin $GH/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
fetch models/3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx $GH/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx
fetch "$HOME/whisper-models/ggml-base.bin" https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin
fetch "$HOME/whisper-models/ggml-small.bin" https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.bin

[ -f config_local.py ] || cp config_local.example.py config_local.py
mkdir -p "$HOME/Movies/Louie/raw" "$HOME/Movies/Louie/reference" "$HOME/Movies/Louie/completed"
echo "Louie is set up. Sign in to the Claude API (see README), then start him with ./run.sh"
