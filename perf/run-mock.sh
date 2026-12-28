#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export QT_QPA_PLATFORM=offscreen
out=${1:-perf/results}
mkdir -p "$out"
if [[ -e "$out/measurements.csv" ]]; then
    echo "Refusing to append a second sweep to $out/measurements.csv" >&2
    exit 1
fi
date -u --iso-8601=seconds
./build/CANVisionPerf --source mock --seconds 60 --csv "$out/measurements.csv" \
    --assignments "$out/mock-native-clusters.csv"
for rate in 1000 5000 10000; do
    for ids in 12 128; do
        date -u --iso-8601=seconds
        ./build/CANVisionPerf --source mock --seconds 60 --rate "$rate" --ids "$ids" \
            --csv "$out/measurements.csv" \
            --assignments "$out/mock-${rate}-${ids}-clusters.csv"
    done
done
date -u --iso-8601=seconds
python3 perf/verify-results.py "$out/measurements.csv"
