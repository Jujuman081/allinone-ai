#!/usr/bin/env bash
# video test: build a 2-image video with narration and check it exists
set -e
export PATH="$HOME/.local/bin:$PATH"; T=$(mktemp -d)
ffmpeg -loglevel error -f lavfi -i color=c=blue:s=320x240 -frames:v 1 "$T/a.png"; ffmpeg -loglevel error -f lavfi -i color=c=red:s=320x240 -frames:v 1 "$T/b.png"
aio-video "$T/o.mp4" --voice "Hello from the test." "$T/a.png" "$T/b.png" >/dev/null; [ -s "$T/o.mp4" ]
echo "video-media ok"
