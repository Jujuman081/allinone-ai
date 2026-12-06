#!/usr/bin/env bash
set -e
T=$(mktemp -d); mkdir -p "$T/src"
printf 'import requests\nr = requests.get("https://api.example-test.org/v1/users")\n@app.get("/health")\ndef h(): pass\n' > "$T/src/a.py"
AIO_HOME="${AIO_HOME:-$HOME/.allinone-ai}"
AIO_OUT="$T/out" python3 "$AIO_HOME/bin/aio-api-map" "$T/src" | grep -q "api.example-test.org"
echo "api-analysis ok"
