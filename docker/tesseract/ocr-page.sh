#!/bin/sh
# Runs the pinned command on the verified PNG from stdin. No preprocessing, no config variables, no word lists.
set -eu
start=$(date +%s%N)
tesseract stdin stdout --dpi 200 --oem 1 --psm "$PSM" -l eng tsv
end=$(date +%s%N)
echo "DOCMESS_ENGINE_WALL_NS=$((end - start))" >&2
echo "DOCMESS_CPU_USEC=$(awk '/^usage_usec/ {print $2}' /sys/fs/cgroup/cpu.stat)" >&2
