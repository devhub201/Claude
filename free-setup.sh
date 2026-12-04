#!/usr/bin/env bash
# One-command setup for free models: installs OmniRoute (free-tier router) and points this chat app at it.
#   ./free-setup.sh            install + start OmniRoute, then print the 2 things only you can do
#   ./free-setup.sh YOUR-KEY   write the key into .env and restart the chat app
set -u
cd "$(dirname "$0")"
PORT=20128
BASE="http://localhost:$PORT"

restart_chat() {
  pkill -f "python3 chat.py" 2>/dev/null; sleep 1
  nohup python3 chat.py > chat.log 2>&1 &
  sleep 2
  echo "Chat app restarted. Log: $(pwd)/chat.log"
}

if [ "${1:-}" != "" ]; then
  KEY="$1"
  touch .env
  grep -v -E '^(CHAT_API_BASE|CHAT_API_KEY)=' .env > .env.tmp || true
  { cat .env.tmp; echo "CHAT_API_BASE=$BASE"; echo "CHAT_API_KEY=$KEY"; } > .env
  rm -f .env.tmp; chmod 600 .env
  echo "Testing the router..."
  code=$(curl -s -o /dev/null -w "%{http_code}" "$BASE/v1/models" -H "Authorization: Bearer $KEY")
  if [ "$code" != "200" ]; then echo "Router answered $code. Check the key and that OmniRoute is running (./free-setup.sh)."; exit 1; fi
  echo "Router OK."
  restart_chat
  echo "Done. Open the chat app, go to Settings > API, press 'Save and detect' once, pick a model (auto) and chat."
  exit 0
fi

if ! command -v node >/dev/null 2>&1; then
  echo "Node.js is missing. Install Node 22 or 24:  apt install -y nodejs npm   (or https://nodejs.org)"; exit 1
fi
major=$(node -v | sed 's/v\([0-9]*\).*/\1/')
if [ "$major" != "22" ] && [ "$major" != "24" ]; then
  echo "Node $(node -v) found, OmniRoute needs 22 or 24. Install it first (https://nodejs.org)."; exit 1
fi

command -v omniroute >/dev/null 2>&1 || npm install -g omniroute || { echo "npm install failed (see the error above)."; exit 1; }
if ! curl -s -o /dev/null "$BASE"; then
  nohup omniroute > omniroute.log 2>&1 &
  for _ in $(seq 1 20); do sleep 1; curl -s -o /dev/null "$BASE" && break; done
fi
curl -s -o /dev/null "$BASE" || { echo "OmniRoute did not start. Run: omniroute doctor   and read omniroute.log"; exit 1; }

cat <<MSG

OmniRoute is running on $BASE (only this machine can reach it. Do not open the port to the internet).

Two steps only you can do, in the OmniRoute dashboard ($BASE):
  1. Providers: connect 2 or 3 free ones (Groq, Gemini, OpenRouter ':free' ...).
  2. Endpoints: create an API key and copy it.
Phone-only? Open the dashboard through an SSH tunnel:  ssh -L $PORT:localhost:$PORT user@your-vps

Then run:   ./free-setup.sh YOUR-KEY
MSG
