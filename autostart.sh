#!/bin/zsh
# Start Louie automatically when you log in to your Mac.
#   ./autostart.sh on      turn it on (and start Louie now)
#   ./autostart.sh off     turn it off (and stop Louie)
#   ./autostart.sh status  show whether it's on
# If Louie crashes he restarts himself; "Quit Louie" from the menu keeps him closed until next login.
set -e
cd "$(dirname "$0")"
DIR="$PWD"
LABEL="com.louie.assistant"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

case "$1" in
  on)
    [ -x .venv/bin/python ] || ./setup.sh
    mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
    cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$DIR/.venv/bin/python</string>
    <string>$DIR/app.py</string>
  </array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>/opt/homebrew/bin:/opt/homebrew/sbin:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/louie.launch.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/louie.launch.log</string>
</dict>
</plist>
EOF
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    launchctl bootstrap "$DOMAIN" "$PLIST"
    echo "Auto-start is ON. Louie will start every time you log in (and is starting now)."
    ;;
  off)
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
    echo "Auto-start is OFF. Start Louie by hand with ./run.sh"
    ;;
  status)
    if [ -f "$PLIST" ]; then echo "Auto-start is ON."; launchctl print "$DOMAIN/$LABEL" 2>/dev/null | grep -E "^\s+state =" || echo "  (not running right now)"
    else echo "Auto-start is OFF."; fi
    ;;
  *) echo "Usage: ./autostart.sh on | off | status"; exit 1 ;;
esac
