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
    """Shortest-path delay and undirected adjacency in a connected graph."""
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
    neighbors = [tuple(sorted(peers.items())) for peers in graph]
    return delays, neighbors, sum(map(len, graph)) // 2


def availability(c, seed, scenario):
    rng = random.Random(seed + 100_000)
    n = c['nodes']
    failed = round(n * c['failure_fraction'])
    down = set(rng.sample(range(n), failed)) if scenario != 'stable' else set()
    perm_down = set()
    rows = []
    joins_by_sec = {}
    horizon = c['duration_s'] + ceil(c['lookup_timeout_ms'] / 1000)
    for second in range(horizon + 1):
        joined = ()
        if scenario != 'stable' and second and second % c['churn_every_s'] == 0:
            pool = sorted(down - perm_down)
            live = [i for i in range(n) if i not in down]
            swap = min(c['churn_swap_count'], len(pool), len(live))
            if swap:
                join = rng.sample(pool, swap)
                leave = rng.sample(live, swap)
                down.difference_update(join)
                down.update(leave)
                joined = tuple(join)
        # В сценарии shock в середине моделирования массово отключаются узлы без возврата
        if scenario == 'shock' and second == c['shock_start_s']:
            shock_count = round(n * c['shock_fraction'])
            extra = set(random.Random(seed + 200_000).sample(
                [i for i in range(n) if i not in down], shock_count))
            perm_down.update(extra)
            down.update(extra)
        if joined:
            joins_by_sec[second] = joined
        rows.append(bytes(i not in down for i in range(n)))
    return rows, joins_by_sec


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
    def __init__(self, c, ids, delays, up, phase_rng):
        self.ids = ids
        self.delays = delays
        self.up = up
        self.digits = c['node_id_bits'] // 4
        self.side = c['leaf_side']
        self.timeout = c['peer_timeout_ms']
        self.deadline = c.get('pastry_lookup_timeout_ms', c['lookup_timeout_ms'])
        self.max_retries = c.get('pastry_max_retries', 1)
        self.period = c['maintenance_s']
        self.phases = [phase_rng.randrange(self.period) for _ in range(len(ids))]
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

    def join_node(self, node, second, rng):
        """Протокол присоединения Pastry: поиск ближайшего узла и обмен Leaf Set / строками таблицы."""
        active = self.up[second]
        live_known = [p for p in self.routes[node].contacts if active[p] and p != node]
        if not live_known:
            live_known = [i for i, on in enumerate(active) if on and i != node]
        if not live_known:
            return 0
        boot = min(live_known, key=lambda p: (self.delays[node][p], p))
        messages = 1  # JOIN_REQ к bootstrap-узлу
        current = boot
        visited = {node, current}
        gathered = set(self.routes[current].contacts) | {current}
        target_key = self.ids[node]
        for _ in range(self.digits):
            moved = False
            for nxt in self.next_hops(current, target_key, visited):
                messages += 1
                visited.add(nxt)
                if active[nxt]:
                    current = nxt
                    gathered.update(self.routes[current].contacts)
                    gathered.add(current)
                    moved = True
                    break
            if not moved:
                break
        messages += 1  # передача накопленного состояния новому узлу
        live_gathered = {p for p in gathered if active[p]}
        self.routes[node] = self.build(node, live_gathered)
        # Рассылка нового состояния соседям из Leaf Set нового узла
        for leaf_peer in self.routes[node].leaves:
            messages += 1
            if active[leaf_peer]:
                messages += 1
                updated = (set(self.routes[leaf_peer].contacts) | {node} | set(self.routes[node].leaves))
                self.routes[leaf_peer] = self.build(leaf_peer, updated)
        return messages

    def maintenance_tick(self, second, rng):
        """Асинхронная периодическая стабилизация таблиц (каждый узел в свою фазу)."""
        active = self.up[second]
        phase = second % self.period
        messages = 0
        updates = {}
        for node, routes in enumerate(self.routes):
            if not active[node] or self.phases[node] != phase:
                continue
            leaves = list(routes.leaves)
            others = sorted(routes.contacts.difference(leaves))
            samples = ([rng.choice(leaves)] if leaves else []) + ([rng.choice(others)] if others else [])
            candidates = set(routes.contacts)
            dead_leaves = [p for p in leaves if not active[p]]
            for p in dead_leaves:
                candidates.discard(p)
            had_failure = bool(dead_leaves)
            for peer in samples:
                messages += 1
                if active[peer]:
                    messages += 1
                    candidates.update(p for p in self.routes[peer].contacts if active[p])
                else:
                    candidates.discard(peer)
                    had_failure = True
            # При обнаружении мёртвых листьев запрашиваем крайние живые листья слева и справа для восстановления инварианта Leaf Set
            if had_failure or len(leaves) - len(dead_leaves) < 2 * self.side:
                own = self.ids[node]
                live_left = [p for p in leaves if active[p] and self.ids[p] < own]
                live_right = [p for p in leaves if active[p] and self.ids[p] > own]
                helpers = []
                if live_left:
                    helpers.append(live_left[-1])
                    if live_left[0] != live_left[-1]:
                        helpers.append(live_left[0])
                if live_right:
                    helpers.append(live_right[0])
                    if live_right[-1] != live_right[0]:
                        helpers.append(live_right[-1])
                for helper in helpers:
                    if helper in samples:
                        continue
                    messages += 1
                    if active[helper]:
                        messages += 1
                        candidates.update(p for p in self.routes[helper].contacts if active[p])
            updates[node] = self.build(node, candidates)
        for node, new_route in updates.items():
            self.routes[node] = new_route
        return messages

    def next_hops(self, node, key, excluded):
        ids = self.ids
        own = ids[node]
        leaf, table, contacts = (self.routes[node].leaves,
                                 self.routes[node].table,
                                 self.routes[node].contacts)
        if leaf and min(own, ids[leaf[0]]) <= key <= max(own, ids[leaf[-1]]):
            neighbors = [peer for peer in leaf if peer not in excluded
                         and (abs(ids[peer] - key), peer) < (abs(own - key), node)]
            if neighbors:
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
            if common > row or (common == row and (abs(ids[peer] - key), peer) < (abs(own - key), node)):
                candidates.append((-common, abs(ids[peer] - key), peer))
        preferred = [match] if match is not None and match not in excluded else []
        ordered = preferred + [peer for _, _, peer in sorted(candidates)]
        if ordered:
            return ordered
        # Резервный обход через ближайшие ещё не посещённые листья при частичном разрушении Leaf Set
        fallback = [peer for peer in leaf if peer not in excluded
                    and (abs(ids[peer] - key), peer) < (abs(own - key), node)]
        return sorted(fallback, key=lambda peer: (abs(ids[peer] - key), peer))

    def lookup(self, origin, key, owner, start):
        time = start
        limit = start + self.deadline
        current = origin
        visited = {origin}
        hops = messages = 0
        dead_on_path = []
        while time < limit and self.up[time // 1000][current]:
            if current == owner:
                if current != origin:
                    time += self.delays[current][origin]
                    messages += 1
                return (int(time <= limit and self.up[time // 1000][origin]),
                        hops, min(time, limit) - start, messages)
            dead_on_node = []
            moved = False
            attempts = 0
            for nxt in self.next_hops(current, key, visited):
                if time >= limit or not self.up[time // 1000][current]:
                    break
                if attempts > self.max_retries:
                    break
                attempts += 1
                messages += 1
                arrives = time + self.delays[current][nxt]
                visited.add(nxt)
                if arrives <= limit and self.up[arrives // 1000][nxt]:
                    current, time = nxt, arrives
                    hops += 1
                    moved = True
                    break
                dead_on_node.append(nxt)
                time += self.timeout
            if not moved:
                break
        return 0, hops, min(time, limit) - start, messages


def ping_pong(origin, key, owner, ids, start, neighbors, delays, up, ttl, deadline):
    """Неструктурированный поиск ping-pong (волновой опрос соседей по неориентированному графу с TTL)."""
    if origin == owner:
        return 1, 0, 0, 0
    limit = start + deadline
    active = up[start // 1000]
    seen = {origin}
    queue = []
    messages = 0
    for peer, link_delay in neighbors[origin]:
        messages += 1
        arr = start + link_delay
        if arr <= limit:
            heappush(queue, (arr, 1, origin, peer))

    found_time = None
    found_hops = 0
    found_node = None

    while queue:
        arr, hops, sender, node = heappop(queue)
        if node in seen or not active[node]:
            continue
        seen.add(node)

        if found_time is None and node == owner:
            found_time = arr
            found_hops = hops
            found_node = node

        if hops < ttl:
            for peer, link_delay in neighbors[node]:
                if peer == sender or peer in seen:
                    continue
                messages += 1
                nxt_arr = arr + link_delay
                if nxt_arr <= limit:
                    heappush(queue, (nxt_arr, hops + 1, node, peer))

    if found_time is not None:
        reply_time = found_time + delays[found_node][origin]
        messages += 1
        ok = int(reply_time <= limit and up[reply_time // 1000][origin])
        return ok, found_hops, min(reply_time, limit) - start, messages

    return 0, 0, deadline, messages


def ping_pong_repair(neighbors, up_now, all_n, rng):
    """Замена отключённых соседей в оверлейном графе ping-pong на живые узлы (поддержание связности)."""
    messages = 0
    adj_sets = [dict(adj) for adj in neighbors]
    live_nodes = [i for i, on in enumerate(up_now) if on]
    for node in live_nodes:
        dead_peers = []
        for peer in list(adj_sets[node].keys()):
            messages += 1
            if up_now[peer]:
                messages += 1
            else:
                dead_peers.append(peer)
        for peer in dead_peers:
            adj_sets[node].pop(peer, None)
            adj_sets[peer].pop(node, None)
        while len(adj_sets[node]) < 6 and len(adj_sets[node]) + 1 < len(live_nodes):
            cand = rng.choice(live_nodes)
            if cand != node and cand not in adj_sets[node] and len(adj_sets[cand]) < 9:
                messages += 2
                d = rng.randint(1, 4)
                adj_sets[node][cand] = d
                adj_sets[cand][node] = d
    return [tuple(sorted(d.items())) for d in adj_sets], messages


def experiment(c, seed, scenario, ids, delays, neighbors, workload, records, state):
    up, joins_by_sec = availability(c, seed, scenario)
    rng = random.Random(seed + 300_000)
    pastry = Pastry(c, ids, delays, up, rng)
    stable = scenario == 'stable'
    n, window_s = c['nodes'], c['window_s']
    ttl = c.get('ping_pong_ttl', 4)
    local_neighbors = list(neighbors)
    pp_state = [len(adj) for adj in local_neighbors]
    window_totals = defaultdict(lambda: [0, 0, 0, 0, 0])

    current_sec = 0

    def advance_to(target_sec):
        nonlocal current_sec, local_neighbors, pp_state
        while current_sec <= target_sec and current_sec < c['duration_s']:
            p_msgs = 0
            if current_sec in joins_by_sec:
                for joined_node in joins_by_sec[current_sec]:
                    p_msgs += pastry.join_node(joined_node, current_sec, rng)
            p_msgs += pastry.maintenance_tick(current_sec, rng)
            pp_msgs = 0
            if current_sec % (4 * c['maintenance_s']) == 105:
                local_neighbors, pp_msgs = ping_pong_repair(local_neighbors, up[current_sec], n, rng)
                pp_state = [len(adj) for adj in local_neighbors]
            w = current_sec // window_s
            active_now = up[current_sec]
            interval = window_totals[w]
            interval[0] += sum(active_now)
            interval[1] += sum(len(r.contacts) for r, on in zip(pastry.routes, active_now) if on)
            interval[2] += p_msgs
            interval[3] += sum(deg for deg, on in zip(pp_state, active_now) if on)
            interval[4] += pp_msgs
            current_sec += 1

    for index, (time, key, source) in enumerate(workload):
        second = time // 1000
        advance_to(second)
        active = up[second]
        origin = source
        while not active[origin]:
            origin = (origin + 1) % n
        owner = find_live_owner(ids, key, active)
        results = (
            ('Pastry', pastry.lookup(origin, key, owner, time)),
            ('ping-pong', ping_pong(origin, key, owner, ids, time, local_neighbors, delays, up,
                                    ttl, c['lookup_timeout_ms'])),
        )
        for algorithm, result in results:
            records.writerow((scenario, seed, algorithm, index, time, f'{key:032x}', owner, origin, *result))

    advance_to(c['duration_s'] - 1)
    for window, (active_seconds, p_entries, p_messages, pp_entries, pp_messages) in sorted(window_totals.items()):
        state.writerow((scenario, seed, window, active_seconds, p_entries, p_messages, pp_entries, pp_messages))
    return ([len(x.contacts) for x in pastry.routes], pp_state) if stable else ([], [])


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
                        'pastry_entry_seconds', 'pastry_maintenance_messages',
                        'pp_entry_seconds', 'pp_maintenance_messages'))
        for seed in c['seeds']:
            rng = random.Random(seed)
            n = c['nodes']
            ids = sorted(rng.getrandbits(c['node_id_bits']) for _ in range(n))
            assert len(set(ids)) == n
            delays, neighbors, edges = graph_delays(n, rng)
            duration = c['duration_s'] * 1000
            workload = []
            for index in range(c['requests']):
                lo, hi = index * duration // c['requests'], (index + 1) * duration // c['requests']
                key = rng.getrandbits(c['node_id_bits'])
                workload.append((rng.randrange(lo, hi), key, rng.randrange(n)))
            runtime[str(seed)] = {'edges': edges, 'max_delay_ms': max(map(max, delays))}
            for scenario in SCENARIOS:
                p_table, pp_table = experiment(c, seed, scenario, ids, delays, neighbors, workload, records, state)
                if p_table:
                    runtime[str(seed)]['stable_pastry_state'] = p_table
                    runtime[str(seed)]['stable_pp_state'] = pp_table
                print(f'{seed} {scenario}: {len(workload)} paired requests', flush=True)
    (output / 'run.json').write_text(json.dumps(runtime, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'config.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'data')
    args = parser.parse_args()
    main(args.config, args.output)