#!/usr/bin/env bash
# Resumable, THROTTLED audio download for Cigars Daily — retries the channel pass with delays
# to get past YouTube rate-limiting. The --download-archive skips already-fetched videos, so
# each round only fetches what's missing. Stops when the archive count stops growing.
set -uo pipefail
cd /mnt/projects/dev/cigar-aficionado-db || exit 1
CH="https://www.youtube.com/channel/UCmsHB4Gx7rYOaAP25d76C3w/videos"
LOG=youtube/download.log
prev=0; stable=0
for round in $(seq 1 30); do
  echo "=== audio download round $round $(date -Is) ===" >> "$LOG"
  yt-dlp -f bestaudio --download-archive youtube/archive.txt --no-overwrites \
    -t sleep --sleep-requests 3 --min-sleep-interval 3 --max-sleep-interval 8 \
    --retries 3 --ignore-errors \
    -o "youtube/audio/%(id)s.%(ext)s" "$CH" >> "$LOG" 2>&1
  now=$(wc -l < youtube/archive.txt 2>/dev/null || echo 0)
  echo "=== round $round done: archive=$now (prev=$prev) ===" >> "$LOG"
  if [ "$now" -ge 615 ]; then echo "DOWNLOAD_COMPLETE" >> "$LOG"; break; fi
  if [ "$now" -le "$prev" ]; then stable=$((stable+1)); else stable=0; fi
  if [ "$stable" -ge 3 ]; then echo "DOWNLOAD_STALLED at $now" >> "$LOG"; break; fi
  prev=$now
  sleep 300   # wait out rate-limit between rounds
done
echo "DOWNLOAD_DRIVER_DONE archive=$(wc -l < youtube/archive.txt)" >> "$LOG"
