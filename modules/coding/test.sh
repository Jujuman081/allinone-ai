#!/usr/bin/env bash
set -e
command -v python3 >/dev/null && python3 -c "print(1+1)" | grep -q 2 && echo "coding ok"
