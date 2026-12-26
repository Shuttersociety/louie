# Louie

A voice assistant for your Mac with a full-screen, sci-fi interface. Say **"Hey Louie"**, ask for something, and he answers out loud.

![Louie talking](docs/louie.jpg)

He hears, recognises your voice and speaks **on your own Mac**. Only the text of your request goes to Claude, which works out the answer.

## What he can do

- **Everyday:** open apps and websites, set the volume, take and read notes, tell the time and the weather
- **Email** (through Apple Mail): list, read, search, sort and draft. He never sends or moves anything until you say yes
- **Your schedule:** reads your bookings live from a Google Sheet
- **Video and photos:** subtitles, cutting silences, vertical versions, compressing, background removal, upscaling. Your originals are never changed
- **Tidy folders:** plans first, asks, and can undo. He never deletes
- **Bigger creative jobs:** hands them to Claude Code, which works in the background
- **System check:** tests 15 things he depends on, with sound effects, CPU load, new emails and your AI agents

![The system check](docs/system-check.jpg)

- **12 free voices** made on your Mac, from "Sentinel" (a cold machine) to natural voices. Say "Louie, switch to Heart"
- **Only your voice:** teach him your voice and he ignores everyone else
- **From your iPhone:** talk to him with a Siri shortcut

## What you need

- A Mac with Apple silicon and a recent macOS
- [Homebrew](https://brew.sh)
- A [Claude API account](https://platform.claude.com). It's separate from a Claude subscription and costs a little per request
- About 1.5 GB of free space for the voice and hearing models

## Install

1. Get the code:
   ```
   git clone https://github.com/Shuttersociety/louie.git ~/Louie
   cd ~/Louie
   ./setup.sh
   ```
   This installs the tools he needs and downloads the models.
2. Sign in to the Claude API, one of these two ways:
   - `brew install anthropics/tap/ant`, then `ant auth login`
   - or create a key at platform.claude.com and add `export ANTHROPIC_API_KEY=...` to `~/.zshrc`. With this one, start him with `./run.sh`: auto-start doesn't read `~/.zshrc`.
3. Start him:
   ```
   ./run.sh
   ```
   macOS asks for permission to use the microphone, and later to control Mail. Click **Allow**.
4. To start him by himself every time you log in: `./autostart.sh on`. After that, double-click **Louie** in the folder to restart him.

## Make him yours

Your settings go in `config_local.py`, which `setup.sh` creates for you. Git ignores that file, so it never gets uploaded. You can put anything from `config.py` in it, for example:

| Setting | What it does |
|---|---|
| `USER_NAME`, `HUD_NAME` | What he calls you |
| `CORE_PLACE`, `CORE_LAT`, `CORE_LON` | Where the weather is for |
| `MEDIA_ROOT` | The folder with your `raw`, `reference` and `completed` files |
| `SCHEDULE_SHEET_ID`, `SCHEDULE_PERSON` | Your bookings sheet and your name in it |
| `SILENCE_RMS` | Raise it if he wakes on background noise |
| `SILENCE_AFTER_SPEECH_S` | How long you can pause in the middle of a sentence |

The shortcuts along the bottom and the AI team panel are lists at the top of `core_dock.py`. The agents and skills there are **examples**: change them to the ones you have in Claude Code.

**A different name?** Change `WAKE_PATTERN` in `config_local.py`, `WAKE_HINT` in `voice.py`, and the name in `brain.py`.

### The schedule sheet

Share the sheet so anyone with the link can view it. **Anyone who has that link can read it**, so keep the ID in `config_local.py` only. He uses two tabs:

- **Requests**, with the columns `Date` (YYYY-MM-DD), `Slot` (like 13:30), `Category`, `Location` and `Photographer`. An empty Photographer means nobody has it yet
- **My shoots**, without fixed names: date in the second column, time in the third, what it is in the fourth

## Keys in the full-screen view

**S** system check · **T** type · **A** AI team panel · **H** only the orb, good for filming · **1**–**0** shortcuts · **Esc** close

## iPhone

He only answers your own devices on [Tailscale](https://tailscale.com), and only with your secret key.

1. Install Tailscale on the Mac and the iPhone, with the same account.
2. In the Shortcuts app, make a shortcut named **Louie**:
   1. **Dictate Text** (Stop Listening: After Pause)
   2. **Get Contents of URL**: `http://YOUR-MAC.YOUR-TAILNET.ts.net:8765/ask`, method POST, header `X-Louie-Key` with the key from `~/Library/Application Support/Louie/iphone_key.txt`, and a JSON body with `text` set to the dictated text
   3. **Get Dictionary Value** `reply`
   4. **Speak Text**
3. Say "Hey Siri, Louie".

Use `/talk` instead of `/ask` to hear the answer on the Mac.

## If something's wrong

- **He doesn't hear you:** a MacBook switches its own microphone off when the lid is closed. Pick another one in his menu → **Microphone**
- **He stops too early:** raise `SILENCE_AFTER_SPEECH_S`
- **He ignores you:** menu → **Learn my voice…** again, or lower `VOICE_MATCH_THRESHOLD`
- **Anything else:** say "Louie, system check", or look in `~/Library/Logs/louie.log`. That log contains what you say and what he answers, so don't share it without reading it first

## Privacy

- Your voice stays on the Mac: listening, voice recognition and the 12 voices all run locally
- Your requests, and what he looks up to answer them (such as email text), are sent to the Claude API
- The weather comes from open-meteo.com. ElevenLabs is optional and off by default

## Files

`app.py` the menu bar app · `voice.py` microphone, wake word, speech · `neural_voice.py` his voices · `brain.py` Claude · `tools.py` what he can do · `core.html` the full-screen look · `syscheck.py` the system check · `config.py` settings

## Built with

[Claude](https://www.anthropic.com/claude), [whisper.cpp](https://github.com/ggerganov/whisper.cpp), [Kokoro](https://github.com/thewh1teagle/kokoro-onnx), [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx), [pywebview](https://pywebview.flowrl.com) and [rumps](https://github.com/jaredks/rumps). They're downloaded during setup and have their own licences.
