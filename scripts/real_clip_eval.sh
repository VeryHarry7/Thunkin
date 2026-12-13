#!/usr/bin/env bash
# Real-clip evaluation (docs/EVALUATION.md section 5, docs/evaluation-log.md).
#
#   scripts/real_clip_eval.sh CLIPS_DIR CLICKS_FILE [OUT_DIR]
#
# CLICKS_FILE has one line per clip (blank lines and lines starting with # are ignored):
#
#   <file name in CLIPS_DIR>  <scale>  <anchor>  [any further `thunkin run` flags]
#   walk01.mp4  1.4  feet  --click 36:410:300 --click 36:415:420 --shadow-click 36:430:610
#   jump02.mp4  1.4  point:30:300:402  --click 30:310:250
#
# Frame numbers count from 0 and the pixels are those of the clip. For each clip the script runs
# `thunkin run` (segmentation backend: $THUNKIN_SEGMENT_BACKEND, default: let thunkin choose, i.e.
# sam2 when available), copies the side-by-side video to OUT_DIR/<name>_compare.mp4 and writes
# OUT_DIR/report.md: an evaluation-log entry with every column filled in except the 1-5 score and
# the notes, which you fill in after watching the videos at full speed. Clips are listed by the
# first 12 characters of their SHA-256 only; nothing from the clips is written into the report.
# Paste the finished entry into docs/evaluation-log.md. M1 needs a median score of at least 3.
set -euo pipefail

if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
  sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
fi
CLIPS=$1
CLICKS=$2
OUT=${3:-real_clip_eval_$(date +%Y%m%d_%H%M%S)}
[ -d "$CLIPS" ] || { echo "error: $CLIPS is not a directory" >&2; exit 1; }
[ -f "$CLICKS" ] || { echo "error: clicks file $CLICKS not found" >&2; exit 1; }
command -v thunkin >/dev/null || { echo "error: thunkin is not on PATH (activate the venv)" >&2; exit 1; }
mkdir -p "$OUT/projects"

sha12() { sha256sum "$1" | cut -c1-12; }
commit=$(git -C "$(dirname "$0")/.." rev-parse --short=12 HEAD 2>/dev/null || echo unknown)
cpu=$(grep -m1 'model name' /proc/cpuinfo 2>/dev/null | cut -d: -f2- | sed 's/^ //' || true)
machine="${cpu:-$(uname -m)}, $(nproc 2>/dev/null || echo '?') cores, $(free -g 2>/dev/null | awk '/Mem:/{print $2" GB RAM"}'), GPU: ${THUNKIN_GPU_NAME:-none}"
backend_flag=()
if [ -n "${THUNKIN_SEGMENT_BACKEND:-}" ]; then
  backend_flag=(--backends "segment=$THUNKIN_SEGMENT_BACKEND")
fi

rows=""
n=0
while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in ''|\#*) continue ;; esac
  read -r -a f <<<"$line"
  if [ "${#f[@]}" -lt 5 ]; then
    echo "error: need at least: file scale anchor --click F:X:Y   (got: $line)" >&2
    exit 1
  fi
  file=${f[0]}; scale=${f[1]}; anchor=${f[2]}; extra=("${f[@]:3}")
  clip="$CLIPS/$file"
  [ -f "$clip" ] || { echo "error: clip $clip not found" >&2; exit 1; }
  n=$((n + 1))
  name=$(printf 'clip%02d' "$n")
  proj="$OUT/projects/$name"
  echo "== $name ($file): scale $scale, anchor $anchor" >&2
  start=$(date +%s)
  status=ok
  if ! thunkin run "$clip" "$proj" --scale "$scale" --anchor "$anchor" "${backend_flag[@]}" \
        "${extra[@]}" 2>"$OUT/$name.log"; then
    status=FAILED
    echo "   failed; see $OUT/$name.log" >&2
  fi
  secs=$(( $(date +%s) - start ))
  [ -f "$proj/output/e001_compare.mp4" ] && cp "$proj/output/e001_compare.mp4" "$OUT/${name}_compare.mp4"
  warn=$(grep -c '^warning:' "$OUT/$name.log" || true)
  rows+="| $name | $(sha12 "$clip") | (describe: length, style, camera) | scale $scale, anchor $anchor | | ${status}, ${secs} s, ${warn} warning(s) |"$'\n'
done <"$CLICKS"

[ "$n" -gt 0 ] || { echo "error: no clips listed in $CLICKS" >&2; exit 1; }
cat >"$OUT/report.md" <<REPORT
### $(date +%Y-%m-%d) M1

- Commit: $commit
- Machine: $machine
- Pipeline: thunkin run ... --backends ${THUNKIN_SEGMENT_BACKEND:+segment=$THUNKIN_SEGMENT_BACKEND}${THUNKIN_SEGMENT_BACKEND:-(segment backend chosen by thunkin; see logs/segment.json)}

| Clip | SHA-256 (12) | Description | Edit parameters | Score (1-5) | Notes |
|---|---|---|---|---|---|
$rows
Median score: <fill in>   (gate: 3)
What limits the score: <one or two sentences>

Watch each OUT_DIR/clipNN_compare.mp4 (original | edited) at full speed and score:
5 = would use as is, 4 = tiny artifacts, 3 = usable with minor artifacts, 2 = visible
problems, 1 = unusable. Per-run details: OUT_DIR/clipNN.log and projects/clipNN/logs/*.json.
REPORT
echo "wrote $OUT/report.md and $n comparison video(s) in $OUT/" >&2
