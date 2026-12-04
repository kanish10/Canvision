"""Validate measurement accounting against independently saved database snapshots."""
import csv
import math
from pathlib import Path
import sys

path = Path(sys.argv[1])
rows = list(csv.DictReader(path.open()))
assert len(rows) == 7, f"expected native + six rate/ID configurations, got {len(rows)}"
assert {(r['workload'], int(r['target_fps']), int(r['requested_ids'])) for r in rows} == {
    ('native', 0, 12),
    *(("paced-random", rate, ids) for rate in (1000, 5000, 10000) for ids in (12, 128)),
}
for row in rows:
    assert row['source'] == 'mock'
    duration = float(row['duration_seconds'])
    total = int(row['frames_processed'])
    assert duration >= 60 and int(row['requested_seconds']) == 60
    assert total > 0 and total == int(row['frames_read'])
    assert math.isclose(float(row['frames_per_second']), total / duration, abs_tol=1e-6)
    assert int(row['distinct_ids']) == int(row['requested_ids'])
    assert 0 < int(row['peak_queue_depth']) <= 10000
    assert row['socket_overruns'] == 'NA'
    assert int(row['queue_dropped']) == int(row['dropped_total']) == int(row['read_errors']) == 0
    name = ('mock-native-clusters.csv' if row['workload'] == 'native' else
            f"mock-{row['target_fps']}-{row['requested_ids']}-clusters.csv")
    states = list(csv.DictReader((path.parent / name).open()))
    assert sum(int(s['frames']) for s in states) == total
    assert len({s['can_id_hex'] for s in states}) == int(row['distinct_ids'])
    assert all(s['source'] == 'mock' for s in states)
    counts = [sum(int(s['cluster']) == cluster for s in states) for cluster in range(4)]
    assert counts == [int(row[f'cluster{cluster}']) for cluster in range(4)]
    assert sum(counts) == int(row['clustered_signals']) == len(states)
    if row['workload'] == 'native':
        assert len(states) == 12 and all(count > 0 for count in counts)
print(f"PASS: {len(rows)} 60-second mock runs; read = drain = per-ID totals; rates and cluster counts verified")
