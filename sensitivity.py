"""Sensitivity of the results to model parameters: one change at a time on a single seed."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import mean
import csv
import json
import os

import simulate as s


ROOT = Path(__file__).resolve().parent
VARIANTS = (
    ('baseline', {}),
    ('pastry_max_retries=0', {'pastry_max_retries': 0}),
    ('pastry_max_retries=2', {'pastry_max_retries': 2}),
    ('leaf_side=4', {'leaf_side': 4}),
    ('leaf_side=16', {'leaf_side': 16}),
    ('maintenance_s=15', {'maintenance_s': 15}),
    ('maintenance_s=60', {'maintenance_s': 60}),
    ('ping_pong_ttl=4', {'ping_pong_ttl': 4}),
    ('ping_pong_ttl=6', {'ping_pong_ttl': 6}),
    ('ping_pong_degree=5', {'ping_pong_degree': 5}),
    ('ping_pong_degree=8', {'ping_pong_degree': 8}),
    ('lookup_timeout_ms=200', {'lookup_timeout_ms': 200}),
    ('peer_timeout_ms=100', {'peer_timeout_ms': 100}),
    ('owner_model=fixed', {'owner_model': 'fixed'}),
    ('owner_model=fixed, ping_pong_ttl=6', {'owner_model': 'fixed', 'ping_pong_ttl': 6}),
)
FIELDS = ('variant', 'scenario', 'algorithm', 'success_pct', 'hops', 'latency_ms',
          'messages', 'maintenance_per_min', 'failures')


def run(task):
    name, overrides, scenario, base, seed = task
    c = {**base, **overrides}
    world = s.build_world(c, seed)
    lookups, state_rows, _ = s.experiment(c, seed, scenario, world[:4])
    algorithms = defaultdict(list)
    for row in lookups:
        algorithms[row[2]].append(row)
    maintenance = defaultdict(float)
    active = sum(row[3] for row in state_rows)
    for row in state_rows:
        maintenance['Pastry'] += row[5]
        maintenance['ping-pong'] += row[7]
    records = []
    for algorithm, rows in algorithms.items():
        ok = [row for row in rows if row[8] == 1]
        reasons = Counter(row[9] for row in rows if row[8] == 0)
        records.append({
            'variant': name, 'scenario': scenario, 'algorithm': algorithm,
            'success_pct': round(100 * len(ok) / len(rows), 3),
            'hops': round(mean(row[10] for row in ok), 3),
            'latency_ms': round(mean(row[11] for row in ok), 3),
            'messages': round(mean(row[12] for row in ok), 2),
            'maintenance_per_min': round(maintenance[algorithm] * 60 / active, 3),
            'failures': ';'.join(f'{k}={v}' for k, v in sorted(reasons.items())),
        })
    return records


def main(config, output, seed, jobs):
    base = json.loads(config.read_text(encoding='utf-8'))
    tasks = [(name, overrides, scenario, base, seed)
             for name, overrides in VARIANTS for scenario in s.SCENARIOS]
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        results = [record for records in pool.map(run, tasks) for record in records]
    with output.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(results)
    for row in results:
        print(' | '.join(str(row[field]) for field in FIELDS), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'config.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'data' / 'sensitivity.csv')
    parser.add_argument('--seed', type=int, default=307)
    parser.add_argument('--jobs', type=int, default=os.cpu_count() or 1)
    args = parser.parse_args()
    main(args.config, args.output, args.seed, args.jobs)
