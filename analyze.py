"""Aggregate paired lookup records into statistics, distributions and time series."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, stdev
import csv
import gzip
import json


ROOT = Path(__file__).resolve().parent
ALGORITHMS = ('Pastry', 'ping-pong')
SCENARIOS = ('stable', 'churn', 'shock')
METRICS = ('hops', 'latency_ms', 'messages')


def describe(values):
    ordered = sorted(values)
    if not ordered:
        return None
    percentile = ordered[(95 * len(ordered) + 99) // 100 - 1]
    return {'mean': mean(ordered), 'sd': stdev(ordered) if len(ordered) > 1 else 0,
            'p95': percentile, 'count': len(ordered)}


def recovery_delay(percentages, threshold, shock_window, num_windows, c):
    """Секунды от сбоя до второго подряд окна не ниже порога (0, если провала в окне обнаружения нет)."""
    lost = [w for w in range(shock_window, shock_window + c['shock_detect_window_s'] // c['window_s'])
            if percentages[w] < threshold]
    if not lost:
        return 0
    for w in range(lost[0] + 1, num_windows - 1):
        if min(percentages[w:w + 2]) >= threshold:
            return (w - shock_window + 2) * c['window_s']
    return None


def aggregate(config, data):
    c = json.loads(config.read_text(encoding='utf-8'))
    groups = defaultdict(list)
    runs = defaultdict(list)
    windows = defaultdict(list)
    shock_windows = defaultdict(list)
    failures = defaultdict(Counter)
    previous = None
    with gzip.open(data / 'lookups.csv.gz', 'rt', encoding='utf-8', newline='') as stream:
        for row in csv.DictReader(stream):
            scenario, algorithm, seed = row['scenario'], row['algorithm'], int(row['seed'])
            pair = (scenario, seed, row['query'], row['t_ms'], row['key'], row['owner'], row['origin'])
            if algorithm == ALGORITHMS[0]:
                assert previous is None
                previous = pair
            else:
                assert previous == pair
                previous = None
            record = tuple(int(row[x]) for x in ('success', *METRICS))
            success, hops, latency, messages = record
            assert 0 <= latency <= c['lookup_timeout_ms'] and messages >= hops
            assert not (success and (latency == 0) != (row['origin'] == row['owner']))
            window = int(row['t_ms']) // (1000 * c['window_s'])
            windows[(scenario, algorithm, window)].append(record)
            if not success:
                failures[(scenario, algorithm)][row['reason']] += 1
            if scenario == 'shock':
                shock_windows[(seed, algorithm, window)].append(success)
            runs[(scenario, algorithm, seed)].append(record)
            groups[(scenario, algorithm)].append(record)
    assert previous is None

    maintenance = defaultdict(list)
    with (data / 'maintenance.csv').open(encoding='utf-8', newline='') as stream:
        for row in csv.DictReader(stream):
            record = tuple(int(row[key]) for key in ('active_node_seconds', 'pastry_entry_seconds',
                                                     'pastry_maintenance_messages',
                                                     'pp_entry_seconds', 'pp_maintenance_messages'))
            maintenance[(row['scenario'], int(row['window']))].append(record)
    metadata = json.loads((data / 'run.json').read_text(encoding='utf-8'))
    p_state = [value for run in metadata.values() for value in run['stable_pastry_state']]
    pp_state = [value for run in metadata.values() for value in run['stable_pp_state']]
    summaries, series, histograms, recovery = {}, {}, {}, {}
    num_windows = c['duration_s'] // c['window_s']
    shock_window = c['shock_start_s'] // c['window_s']
    for (scenario, algorithm), rows in groups.items():
        label = f'{scenario}/{algorithm}'
        assert len(rows) == c['requests'] * len(c['seeds'])
        successes = [row for row in rows if row[0]]
        per_run = [runs[(scenario, algorithm, seed)] for seed in c['seeds']]
        assert all(len(run) == c['requests'] for run in per_run)
        summary = {k: describe([row[i] for row in successes]) for i, k in enumerate(METRICS, 1)}
        summary['success'] = describe([100 * sum(row[0] for row in run) / len(run) for run in per_run])
        summary['successes'] = len(successes)
        summary['failures'] = dict(failures[(scenario, algorithm)])
        summary['state'] = describe(p_state if algorithm == 'Pastry' else pp_state) if scenario == 'stable' else None
        series[label] = []
        for window in range(num_windows):
            observations = windows[(scenario, algorithm, window)]
            good = [row for row in observations if row[0]]
            active, p_ent, p_msg, pp_ent, pp_msg = map(sum, zip(*maintenance[(scenario, window)]))
            ent = p_ent if algorithm == 'Pastry' else pp_ent
            msg = p_msg if algorithm == 'Pastry' else pp_msg
            result = {k: mean(row[i] for row in good) if good else None for i, k in enumerate(METRICS, 1)}
            result.update(window=window, success=100 * len(good) / len(observations),
                          state=ent / active,
                          maintenance=msg * 60 / active)
            series[label].append(result)
        total_active = sum(row[0] for w in range(num_windows) for row in maintenance[(scenario, w)])
        total_messages = sum(row[2 if algorithm == 'Pastry' else 4]
                             for w in range(num_windows) for row in maintenance[(scenario, w)])
        summary['maintenance'] = total_messages * 60 / total_active
        summaries[label] = summary
        histograms[label] = dict(sorted(Counter(row[1] for row in successes).items()))
        if scenario == 'shock':
            recovery[algorithm] = []
            for seed in c['seeds']:
                by_window = [shock_windows[(seed, algorithm, w)] for w in range(num_windows)]
                percentages = [100 * mean(by_window[w]) for w in range(num_windows)]
                eligible = [flag for w in range(shock_window - 5, shock_window) for flag in by_window[w]]
                baseline = 100 * mean(eligible)
                steady = mean(percentages[num_windows - 10:])
                event = {'seed': seed, 'baseline': baseline, 'first_window': percentages[shock_window],
                         'steady': steady, 'steady_gap': baseline - steady}
                for key, margin in (('seconds', c['recovery_margin_pp']),
                                    ('seconds_strict', c['recovery_strict_margin_pp'])):
                    event[key] = recovery_delay(percentages, baseline - margin, shock_window, num_windows, c)
                    event['threshold' if key == 'seconds' else 'threshold_strict'] = baseline - margin
                recovery[algorithm].append(event)
    return {'summary': summaries, 'series': series, 'histograms': histograms,
            'recovery': recovery, 'transport': {s: {k: v for k, v in run.items()
                                                   if not k.startswith('stable_')} for s, run in metadata.items()}}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'config.json')
    parser.add_argument('--data', type=Path, default=ROOT / 'data')
    args = parser.parse_args()
    result = aggregate(args.config, args.data)
    (args.data / 'summary.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    for label, stats in result['summary'].items():
        print(label, {k: round(v['mean'], 3) if isinstance(v, dict) and 'mean' in v else v for k, v in stats.items()})
    for algorithm, events in result['recovery'].items():
        print('Recovery', algorithm, events)
