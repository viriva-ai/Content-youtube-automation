#!/usr/bin/env bash
# Runner side of the source handoff (see es/handoff.py). Usage: fetch_handoff.sh <video_id> <project_dir|"">
# 1) private draft release handoff-<id> (made on the box with 'python -m es handoff <item>'), else
# 2) a direct yt-dlp download (YouTube usually answers "Sign in to confirm you're not a bot" on runners;
#    we never pass cookies to get around that).
set -euo pipefail
VID="$1"; PROJ="${2:-}"; TAG="handoff-$VID"
mkdir -p sources
if gh release view "$TAG" --json isDraft -q .isDraft 2>/dev/null | grep -qx true; then
  gh release download "$TAG" -p "$VID.mp4" -D sources --clobber
  if [ -n "$PROJ" ]; then
    mkdir -p "$PROJ/images"
    gh release download "$TAG" -p "*.jpg" -D "$PROJ/images" --clobber 2>/dev/null || true
    gh release download "$TAG" -p "*.png" -D "$PROJ/images" --clobber 2>/dev/null || true
  fi
  echo "source + images from private draft release $TAG: $(du -h "sources/$VID.mp4" | cut -f1)"
elif yt-dlp -f "bv*[height<=1080]+ba/b[height<=1080]" --merge-output-format mp4 -o "sources/$VID.mp4" "https://www.youtube.com/watch?v=$VID"; then
  echo "source downloaded directly from YouTube"
else
  echo "::error::No source for $VID. YouTube blocks downloads on GitHub runners. On the box run: python -m es handoff <item_id>"
  exit 1
fi
