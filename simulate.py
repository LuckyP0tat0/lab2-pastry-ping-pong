"""Reproduce the paired Pastry and ping-pong experiments using Python 3."""
from argparse import ArgumentParser
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from heapq import heappop, heappush
from math import ceil, gcd
from pathlib import Path
import csv
import gzip
import json
import random


ROOT = Path(__file__).resolve().parent
SCENARIOS = ('stable', 'churn', 'shock')
FIELDS = ('scenario', 'seed', 'algorithm', 'query', 't_ms', 'key', 'owner',
          'origin', 'success', 'hops', 'latency_ms', 'messages')


def graph_delays(n, rng):
    """Shortest-path delay in a connected graph of bidirectional links."""
    graph = [dict() for _ in range(n)]

    def connect(a, b):
        delay = rng.randint(1, 4)
        graph[a][b] = graph[b][a] = delay

    for node in range(n):
        connect(node, (node + 1) % n)
    for node in range(n):
        while len(graph[node]) < 6:
            peer = rng.randrange(n)
            if peer != node and peer not in graph[node]:
                connect(node, peer)

    delays = []
    for origin in range(n):
        row = [10**9] * n
        row[origin] = 0
        queue = [(0, origin)]
        while queue:
            elapsed, current = heappop(queue)
            if elapsed != row[current]:
                continue
            for peer, delay in graph[current].items():
                candidate = elapsed + delay
                if candidate < row[peer]:
                    row[peer] = candidate
                    heappush(queue, (candidate, peer))
        delays.append(bytes(row))
    return delays, sum(map(len, graph)) // 2


def availability(c, seed, scenario):
    rng = random.Random(seed + 100_000)
    n = c['nodes']
    failed = round(n * c['failure_fraction'])
    down = set(rng.sample(range(n), failed)) if scenario != 'stable' else set()
    rows = []
    horizon = c['duration_s'] + ceil(c['lookup_timeout_ms'] / 1000)
    for second in range(horizon + 1):
        if scenario != 'stable' and second and second % c['churn_every_s'] == 0:
            join = rng.sample(sorted(down), c['churn_swap_count'])
            leave = rng.sample([i for i in range(n) if i not in down], c['churn_swap_count'])
            down.difference_update(join)
            down.update(leave)
        # В сценарии shock на 15-й минуте массово отключаются узлы без искусственного возврата
        if scenario == 'shock' and second == c['shock_start_s']:
            shock_count = round(n * c['shock_fraction'])
            extra = set(random.Random(seed + 200_000).sample(
                [i for i in range(n) if i not in down], shock_count))
            down.update(extra)
        rows.append(bytes(i not in down for i in range(n)))
    return rows


def prefix(first, second, digits):
    return digits - ((first ^ second).bit_length() + 3) // 4


def find_live_owner(ids, key, active):
    """Ближайший по числовому ID активный узел (ответственный за ключ в DHT)."""
    n = len(ids)
    split = bisect_left(ids, key)
    left, right = split - 1, split
    best = None
    best_dist = None
    while left >= 0 or right < n:
        if left >= 0:
            if active[left]:
                dist = abs(ids[left] - key)
                if best_dist is None or (dist, left) < (best_dist, best):
                    best, best_dist = left, dist
                left = -1  # ближайший живой слева найден
            else:
                left -= 1
        if right < n:
            if active[right]:
                dist = abs(ids[right] - key)
                if best_dist is None or (dist, right) < (best_dist, best):
                    best, best_dist = right, dist
                right = n  # ближайший живой справа найден
            else:
                right += 1
    return best


@dataclass(slots=True)
class Routes:
    leaves: tuple
    table: dict
    contacts: frozenset


class Pastry:
    def __init__(self, c, ids, delays, up):
        self.ids = ids
        self.delays = delays
        self.up = up
        self.digits = c['node_id_bits'] // 4
        self.side = c['leaf_side']
        self.timeout = c['peer_timeout_ms']
        self.deadline = c['lookup_timeout_ms']
        initial = [i for i, active in enumerate(up[0]) if active]
        self.routes = [self.build(node, initial) for node in range(len(ids))]

    def build(self, node, peers):
        own = self.ids[node]
        slots = {}
        below, above = [], []
        delays = self.delays[node]
        for peer in peers:
            if peer == node:
                continue
            peer_id = self.ids[peer]
            row = prefix(own, peer_id, self.digits)
            column = (peer_id >> (4 * (self.digits - row - 1))) & 15
            slot = (row, column)
            previous = slots.get(slot)
            if previous is None or (delays[peer], peer) < (delays[previous], previous):
                slots[slot] = peer
            (below if peer_id < own else above).append(peer)
        leaves = tuple(sorted(below)[-self.side:] + sorted(above)[:self.side])
        return Routes(leaves, slots, frozenset(leaves).union(slots.values()))

    def maintenance(self, second, rng):
        active = self.up[second]
        next_routes = self.routes.copy()
        messages = 0
        for node, routes in enumerate(self.routes):
            if not active[node]:
                continue
            leaves = list(routes.leaves)
            others = sorted(routes.contacts.difference(leaves))
            samples = ([rng.choice(leaves)] if leaves else []) + ([rng.choice(others)] if others else [])
            candidates = set(routes.contacts)
            for peer in samples:
                messages += 1
                if active[peer]:
                    messages += 1
                    candidates.update(self.routes[peer].contacts)
                else:
                    candidates.discard(peer)
            next_routes[node] = self.build(node, candidates)
        self.routes = next_routes
        return messages

    def next_hops(self, node, key, excluded):
        ids = self.ids
        own = ids[node]
        leaf, table, contacts = (self.routes[node].leaves,
                                 self.routes[node].table,
                                 self.routes[node].contacts)
        if leaf and min(own, ids[leaf[0]]) <= key <= max(own, ids[leaf[-1]]):
            neighbors = (peer for peer in leaf if peer not in excluded
                         and (abs(ids[peer] - key), peer) < (abs(own - key), node))
            return sorted(neighbors, key=lambda peer: (abs(ids[peer] - key), peer))
        row = prefix(own, key, self.digits)
        if row == self.digits:
            return []
        column = (key >> (4 * (self.digits - row - 1))) & 15
        match = table.get((row, column))
        candidates = []
        for peer in contacts:
            if peer in excluded or peer == match:
                continue
            common = prefix(ids[peer], key, self.digits)
            if common > row or (common == row and abs(ids[peer] - key) < abs(own - key)):
                candidates.append((-common, abs(ids[peer] - key), peer))
        preferred = [match] if match is not None and match not in excluded else []
        return preferred + [peer for _, _, peer in sorted(candidates)]

    def lookup(self, origin, key, owner, start):
        time = start
        limit = start + self.deadline
        current = origin
        visited = {origin}
        hops = messages = 0
        while time < limit and self.up[time // 1000][current]:
            if current == owner:
                if current != origin:
                    time += self.delays[current][origin]
                    messages += 1
                return (int(time <= limit and self.up[time // 1000][origin]),
                        hops, min(time, limit) - start, messages)
            for nxt in self.next_hops(current, key, visited):
                if time >= limit or not self.up[time // 1000][current]:
                    break
                messages += 1
                arrives = time + self.delays[current][nxt]
                visited.add(nxt)
                if arrives <= limit and self.up[arrives // 1000][nxt]:
                    current, time = nxt, arrives
                    hops += 1
                    break
                time += self.timeout
            else:
                break
        return 0, hops, min(time, limit) - start, messages


def ping_pong(origin, owner, start, first, stride, delays, up, timeout, deadline):
    if origin == owner:
        return 1, 0, 0, 0
    time, limit = start, start + deadline
    row = delays[origin]
    n = len(row)
    peer = first
    messages = hops = 0
    for _ in range(n):
        if time >= limit or not up[time // 1000][origin]:
            break
        if peer != origin:
            messages += 1
            arrival = time + row[peer]
            if arrival <= limit and up[arrival // 1000][peer]:
                hops += 1
                messages += 1
                time = arrival + row[peer]
                if peer == owner:
                    return int(time <= limit and up[time // 1000][origin]), hops, min(time, limit) - start, messages
            else:
                time += timeout
        peer = (peer + stride) % n
    return 0, hops, min(time, limit) - start, messages


def experiment(c, seed, scenario, ids, delays, workload, records, state):
    up = availability(c, seed, scenario)
    pastry = Pastry(c, ids, delays, up)
    rng = random.Random(seed + 300_000)
    repair = 0
    stable = scenario == 'stable'
    n, window_s = c['nodes'], c['window_s']
    known_state = [len(x.contacts) for x in pastry.routes]
    window_totals = defaultdict(lambda: [0, 0, 0])
    for index, (time, key, source, first, stride) in enumerate(workload):
        second = time // 1000
        while repair <= second:
            # Служебные сообщения отправляются и в стабильной сети
            messages = pastry.maintenance(repair, rng) if repair else 0
            if messages:
                known_state = [len(x.contacts) for x in pastry.routes]
            until = min(repair + c['maintenance_s'], c['duration_s'])
            for t in range(repair, until):
                interval = window_totals[t // window_s]
                interval[0] += sum(up[t])
                interval[1] += sum(size for size, online in zip(known_state, up[t]) if online)
            window_totals[repair // window_s][2] += messages
            repair += c['maintenance_s']
        active = up[second]
        origin = source
        while not active[origin]:
            origin = (origin + 1) % n
        # Динамический владелец ключа — ближайший живой узел
        owner = find_live_owner(ids, key, active)
        results = (
            ('Pastry', pastry.lookup(origin, key, owner, time)),
            ('ping-pong', ping_pong(origin, owner, time, first, stride, delays, up,
                                   c['peer_timeout_ms'], c['lookup_timeout_ms'])),
        )
        for algorithm, result in results:
            records.writerow((scenario, seed, algorithm, index, time, f'{key:032x}', owner, origin, *result))
    for window, (active_seconds, entries, messages) in window_totals.items():
        state.writerow((scenario, seed, window, active_seconds, entries, messages))
    return known_state if stable else []


def main(config, output):
    c = json.loads(config.read_text(encoding='utf-8'))
    assert c['duration_s'] % c['window_s'] == 0
    assert c['window_s'] % c['maintenance_s'] == 0
    assert c['node_id_bits'] % 4 == 0
    output.mkdir(parents=True, exist_ok=True)
    runtime = {}
    with gzip.open(output / 'lookups.csv.gz', 'wt', encoding='utf-8', newline='') as lookup_file, (
        output / 'maintenance.csv'
    ).open('w', encoding='utf-8', newline='') as maintenance_file:
        records, state = csv.writer(lookup_file), csv.writer(maintenance_file)
        records.writerow(FIELDS)
        state.writerow(('scenario', 'seed', 'window', 'active_node_seconds',
                        'pastry_entry_seconds', 'pastry_maintenance_messages'))
        for seed in c['seeds']:
            rng = random.Random(seed)
            n = c['nodes']
            ids = sorted(rng.getrandbits(c['node_id_bits']) for _ in range(n))
            assert len(set(ids)) == n
            delays, edges = graph_delays(n, rng)
            strides = [step for step in range(1, n) if gcd(n, step) == 1]
            duration = c['duration_s'] * 1000
            workload = []
            for index in range(c['requests']):
                lo, hi = index * duration // c['requests'], (index + 1) * duration // c['requests']
                key = rng.getrandbits(c['node_id_bits'])
                workload.append((rng.randrange(lo, hi), key, rng.randrange(n),
                                 rng.randrange(n), rng.choice(strides)))
            runtime[str(seed)] = {'edges': edges, 'max_delay_ms': max(map(max, delays))}
            for scenario in SCENARIOS:
                table = experiment(c, seed, scenario, ids, delays, workload, records, state)
                if table:
                    runtime[str(seed)]['stable_pastry_state'] = table
                print(f'{seed} {scenario}: {len(workload)} paired requests', flush=True)
    (output / 'run.json').write_text(json.dumps(runtime, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'config.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'data')
    args = parser.parse_args()
    main(args.config, args.output)