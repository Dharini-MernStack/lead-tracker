#!/bin/bash
# ============================================
# Auto-Dharini Lead Tracker — Launcher
# Starts server + scraper cleanly
# ============================================

PROJECT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
PIDFILE="$PROJECT_DIR/.server.pid"
LOGFILE="$PROJECT_DIR/server.log"
PORT=5050

# Kill any existing instance cleanly
if [ -f "$PIDFILE" ]; then
    OLD_PID=$(cat "$PIDFILE")
    if kill -0 "$OLD_PID" 2>/dev/null; then
        echo "🛑 Stopping old server (PID $OLD_PID)..."
        kill "$OLD_PID" 2>/dev/null
        sleep 2
        kill -9 "$OLD_PID" 2>/dev/null
    fi
    rm -f "$PIDFILE"
fi

# Also kill anything lingering on port 5050
lsof -ti :$PORT | xargs kill -9 2>/dev/null

# Wait a beat for port to free
sleep 1

cd "$PROJECT_DIR"

echo "============================================" >> "$LOGFILE"
echo "🚀 Starting at $(date)" >> "$LOGFILE"
echo "============================================" >> "$LOGFILE"

# Start server in background, log output
/Library/Frameworks/Python.framework/Versions/3.14/bin/python3 app.py >> "$LOGFILE" 2>&1 &
SERVER_PID=$!
echo $SERVER_PID > "$PIDFILE"

echo "✅ Lead Tracker started (PID $SERVER_PID)"
echo "   📍 http://localhost:$PORT"
echo "   📄 Logs: $LOGFILE"

# macOS notification
osascript -e 'display notification "Server running on localhost:5050\nScraper active 🤖" with title "☀️ Auto-Dharini Ready" sound name "Glass"' 2>/dev/null

exit 0
