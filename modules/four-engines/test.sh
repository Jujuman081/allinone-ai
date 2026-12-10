#!/usr/bin/env bash
set -e
python3 "$AIO_REPO/hub/aio_hub.py" route "latest naira exchange rate" | grep -q '^research'
python3 "$AIO_REPO/hub/aio_hub.py" route "list the files in this folder" | grep -q '^tools'
python3 -m unittest discover -s "$AIO_REPO/hub/tests" -q
echo "four-engines ok"
