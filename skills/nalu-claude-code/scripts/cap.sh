#!/usr/bin/env bash
# cap.sh <command...>  -- run a command whose output may be long; keep the full output on disk, print only its head
# and tail plus the path (owner 2026-12-07, Codex context study: every line of a tool output is re-sent on every later
# model step of the thread, so a 9K-token `sed -n` early in a thread cost 4.3 credits).
#
#   NALU_CAP_LINES  lines kept from each end (default 40)
#   NALU_CAP_BYTES  outputs up to this size are printed whole (default 6000)
# Exit code: the command's own.
set -u
if [ "$#" -eq 0 ]; then
  echo "usage: cap.sh <command...>" >&2
  exit 2
fi
keep="${NALU_CAP_LINES:-40}"
limit="${NALU_CAP_BYTES:-6000}"
dir="${TMPDIR:-/tmp}/nalu_cap"
mkdir -p "$dir"
out="$dir/$(date -u +%Y%m%dT%H%M%SZ)_$$.txt"
"$@" >"$out" 2>&1
rc=$?
size=$(wc -c <"$out" | tr -d ' ')
if [ "$size" -le "$limit" ]; then
  cat "$out"
  rm -f "$out"
  exit "$rc"
fi
lines=$(wc -l <"$out" | tr -d ' ')
head -n "$keep" "$out"
echo "…（共 ${lines} 行 / ${size} 字节，中间省略；完整输出：$out —— 用 rg -n '<关键词>' $out 或 sed -n 'A,Bp' $out 取需要的部分）…"
tail -n "$keep" "$out"
exit "$rc"
