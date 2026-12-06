#!/usr/bin/env bash
# core test: memory store round-trip + registry lists modules
set -e
AIO_HOME="${AIO_HOME:-$HOME/.allinone-ai}"; export AIO_MEMORY_DB="$(mktemp -u)/m.db"
"$AIO_HOME/bin/aio-memory" add "core-test-fact-$$" --tag test >/dev/null
"$AIO_HOME/bin/aio-memory" search "core-test-fact-$$" | grep -q "core-test-fact-$$"
"$AIO_HOME/bin/aio-registry" list >/dev/null
echo "core ok"
