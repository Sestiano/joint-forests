#!/bin/sh
# Serves the site folder on this computer only (http://127.0.0.1) and opens it in the browser.
# The map needs a web server: browsers block it when the page is opened as a file.
cd "$(dirname "$0")/sito" || exit 1
if ! command -v python3 >/dev/null 2>&1; then
  echo "Serve Python 3 (https://www.python.org/downloads/)."
  exit 1
fi
port=8765
while [ "$port" -lt 8800 ] && python3 -c "import socket,sys; s=socket.socket(); sys.exit(s.connect_ex(('127.0.0.1', $port)) != 0)"; do
  port=$((port + 1))
done
url="http://127.0.0.1:$port/"
echo "Sito aperto su $url"
echo "Lascia aperta questa finestra mentre usi il sito; chiudila (o premi Ctrl+C) per fermarlo."
(sleep 1; if [ "$(uname)" = Darwin ]; then open "$url"; else xdg-open "$url" >/dev/null 2>&1; fi) &
exec python3 -m http.server "$port" --bind 127.0.0.1
