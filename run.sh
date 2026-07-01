#!/bin/bash

# Configuration
PORT=3001
SUBDOMAIN_FILE="$HOME/.learnwithme-tunnel-subdomain"
ENABLE_TUNNEL=true # Toggle as needed

# 1. Ensure a consistent subdomain exists
if [ ! -f "$SUBDOMAIN_FILE" ]; then
    RAND_ID=$(LC_ALL=C tr -dc 'a-z0-9' < /dev/urandom | head -c 6)
    echo "user-learnwithme-$RAND_ID" > "$SUBDOMAIN_FILE"
fi
SUBDOMAIN=$(cat "$SUBDOMAIN_FILE")

# 2. Cleanup: Stop any existing instances before starting
echo "Refreshing environment..."
pkill -f "fastmcp dev" 2>/dev/null
pkill -f "localtunnel" 2>/dev/null

# 3. Cleanup Function: Handles closing everything on Ctrl+C
cleanup() {
    echo -e "\nShutting down..."
    kill $(jobs -p) 2>/dev/null
    exit 0
}
trap cleanup INT TERM

# 4. Start the MCP Server
source .venv/bin/activate
echo "Starting Server on http://localhost:$PORT/mcp"
# fastmcp dev apps mcp_server/server.py:mcp --mcp-port $PORT --dev-port 9090 &
uvicorn mcp_server.server:app --host 0.0.0.0 --port $PORT &
SERVER_PID=$!

# 5. Start the Tunnel Loop (if enabled)
if [ "$ENABLE_TUNNEL" = true ]; then
    echo "Tunnel URL: https://${SUBDOMAIN}.loca.lt/mcp"
    (
        while true; do
            npx localtunnel --port $PORT --subdomain "$SUBDOMAIN"
            sleep 2
        done
    ) &
fi

# Keep the script alive and wait for the server process
wait