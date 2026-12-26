#!/bin/zsh
# Starts the Louie menu bar app. Look for the microphone icon at the top of your screen.
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || ./setup.sh
exec .venv/bin/python app.py
