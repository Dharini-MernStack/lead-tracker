#!/bin/bash
# Stop the Lead Tracker server
PROJECT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
PIDFILE="$PROJECT_DIR/.server.pid"

if [ -f "$PIDFILE" ]; then
    PID=$(cat "$PIDFILE")
    if kill -0 "$PID" 2>/dev/null; then
        kill "$PID"
        echo "🛑 Server stopped (PID $PID)"
    else
        echo "⚠️  Server wasn't running"
    fi
    rm -f "$PIDFILE"
else
    echo "⚠️  No PID file found"
fi

# Clean up port just in case
lsof -ti :5050 | xargs kill -9 2>/dev/null
