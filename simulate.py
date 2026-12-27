"""Reproduce the paired Pastry and ping-pong experiments using Python 3."""
from argparse import ArgumentParser
from bisect import bisect_left
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from heapq import heappop, heappush
from math import ceil
from pathlib import Path
import csv
import gzip
import json
import os
import random


ROOT = Path(__file__).resolve().parent
SCENARIOS = ('stable', 'churn', 'shock')
FIELDS = ('scenario', 'seed', 'algorithm', 'query', 't_ms', 'key', 'owner',
          'origin', 'success', 'reason', 'hops', 'latency_ms', 'messages')


def graph_delays(n, rng, degree=6):
    """Shortest-path delay and undirected adjacency in a connected graph."""
    graph = [dict() for _ in range(n)]

    def connect(a, b):
        delay = rng.randint(1, 4)
        graph[a][b] = graph[b][a] = delay

    for node in range(n):
        connect(node, (node + 1) % n)
    for node in range(n):
        while len(graph[node]) < degree:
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
    """Пошаговая доступность узлов и список возвращений (join) по секундам."""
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


def ring_gap(a, b, ring):
    """Кольцевое расстояние между идентификаторами по модулю ring."""
    d = abs(a - b)
    return min(d, ring - d)


def find_live_owner(ids, key, active, ring):
    """Ближайший живой узел по кольцевому расстоянию (переход через 0 учитывается)."""
    n = len(ids)
    split = bisect_left(ids, key) % n
    candidates = []
    for step in range(n):
        i = (split + step) % n
        if active[i]:
            candidates.append((ring_gap(ids[i], key, ring), i))
            break
    for step in range(1, n + 1):
        i = (split - step) % n
        if active[i]:
            candidates.append((ring_gap(ids[i], key, ring), i))
            break
    return min(candidates)[1]


@dataclass(slots=True)
class Routes:
    left: tuple
    right: tuple
    table: dict
    contacts: frozenset

    @property
    def leaves(self):
        return self.left + self.right


class Pastry:
    def __init__(self, c, ids, delays, up, phase_rng):
        self.ids = ids
        self.ring = 1 << c['node_id_bits']
        self.delays = delays
        self.up = up
        self.digits = c['node_id_bits'] // 4
        self.side = c['leaf_side']
        self.timeout = c['peer_timeout_ms']
        self.deadline = c['lookup_timeout_ms']
        self.retries = c['pastry_max_retries']
        self.period = c['maintenance_s']
        self.bootstrap = tuple(range(c['bootstrap_nodes']))
        self.phases = [phase_rng.randrange(self.period) for _ in ids]
        initial = [i for i, active in enumerate(up[0]) if active]
        self.routes = [self.build(node, initial) for node in range(len(ids))]

    def build(self, node, peers):
        own = self.ids[node]
        ring = self.ring
        delays = self.delays[node]
        table = {}
        below, above = [], []
        for peer in peers:
            if peer == node:
                continue
            peer_id = self.ids[peer]
            row = prefix(own, peer_id, self.digits)
            column = (peer_id >> (4 * (self.digits - row - 1))) & 15
            slot = (row, column)
            previous = table.get(slot)
            if previous is None or (delays[peer], peer) < (delays[previous], previous):
                table[slot] = peer
            above.append(((peer_id - own) % ring, peer))
            below.append(((own - peer_id) % ring, peer))
        right = tuple(peer for _, peer in sorted(above)[:self.side])
        left = tuple(peer for _, peer in sorted(below)[:self.side])
        return Routes(left, right, table, frozenset(left + right).union(table.values()))

    def forget(self, node, peer):
        self.routes[node] = self.build(node, self.routes[node].contacts - {peer})

    @staticmethod
    def verify(contacts, active):
        """Проверка новых контактов перед включением в состояние: ответ 2 сообщения, отказ 1."""
        alive = set()
        messages = 0
        for peer in contacts:
            if active[peer]:
                messages += 2
                alive.add(peer)
            else:
                messages += 1
        return alive, messages

    def join_node(self, node, second, rng):
        """Возврат узла: контакт с живым bootstrap-узлом, обход к своему ID, объявление листьям."""
        active = self.up[second]
        messages = 0
        known = sorted(set(self.routes[node].contacts) | (set(self.bootstrap) - {node}),
                       key=lambda p: (self.delays[node][p], p))
        boot = None
        for peer in known:
            messages += 1
            if active[peer]:
                boot = peer
                break
        if boot is None:
            return messages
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
        messages += 1
        alive, cost = self.verify(self.build(node, gathered).contacts, active)
        messages += cost
        self.routes[node] = self.build(node, alive)
        for leaf in self.routes[node].leaves:
            messages += 1
            if active[leaf]:
                messages += 1
                updated = set(self.routes[leaf].contacts) | {node} | set(self.routes[node].leaves)
                self.routes[leaf] = self.build(leaf, updated)
        return messages

    def maintenance_tick(self, second, rng):
        """Фаза узла: 4 проверки (ближайшие листья слева и справа, случайный лист, случайная запись таблицы)."""
        active = self.up[second]
        phase = second % self.period
        messages = 0
        updates = {}
        for node, routes in enumerate(self.routes):
            if not active[node] or self.phases[node] != phase:
                continue
            leaves = routes.leaves
            others = sorted(routes.contacts.difference(leaves))
            probes = []
            if routes.left:
                probes.append(routes.left[0])
            if routes.right:
                probes.append(routes.right[0])
            if leaves:
                probes.append(rng.choice(leaves))
            if others:
                probes.append(rng.choice(others))
            candidates = set(routes.contacts)
            dead = set()
            for peer in dict.fromkeys(probes):
                if active[peer]:
                    messages += 2
                    candidates.update(self.routes[peer].contacts)
                else:
                    messages += 1
                    dead.add(peer)
            for side in (routes.left, routes.right):
                alive = [p for p in side if p not in dead]
                if alive and len(alive) < self.side:
                    helper = alive[-1]
                    if active[helper]:
                        messages += 2
                        candidates.update(self.routes[helper].contacts)
                    else:
                        messages += 1
                        dead.add(helper)
            fresh = self.build(node, candidates).contacts - routes.contacts - dead
            alive, cost = self.verify(fresh, active)
            messages += cost
            dead |= fresh - alive
            candidates -= dead
            updates[node] = self.build(node, candidates)
        for node, routes in updates.items():
            self.routes[node] = routes
        return messages

    def next_hops(self, node, key, excluded):
        ids = self.ids
        ring = self.ring
        own = ids[node]
        routes = self.routes[node]
        own_gap = ring_gap(own, key, ring)
        lo = ids[routes.left[-1]] if routes.left else own
        hi = ids[routes.right[-1]] if routes.right else own
        if (key - lo) % ring <= (hi - lo) % ring:
            closer = [peer for peer in routes.leaves if peer not in excluded
                      and (ring_gap(ids[peer], key, ring), peer) < (own_gap, node)]
            return sorted(closer, key=lambda peer: (ring_gap(ids[peer], key, ring), peer))
        row = prefix(own, key, self.digits)
        if row == self.digits:
            return []
        column = (key >> (4 * (self.digits - row - 1))) & 15
        match = routes.table.get((row, column))
        candidates = []
        for peer in routes.contacts:
            if peer in excluded or peer == match:
                continue
            common = prefix(ids[peer], key, self.digits)
            gap = ring_gap(ids[peer], key, ring)
            if common > row or (common == row and (gap, peer) < (own_gap, node)):
                candidates.append((-common, gap, peer))
        preferred = [match] if match is not None and match not in excluded else []
        ordered = preferred + [peer for _, _, peer in sorted(candidates)]
        if ordered:
            return ordered
        fallback = [peer for peer in routes.leaves if peer not in excluded
                    and (ring_gap(ids[peer], key, ring), peer) < (own_gap, node)]
        return sorted(fallback, key=lambda peer: (ring_gap(ids[peer], key, ring), peer))

    def lookup(self, origin, key, owner, start):
        time = start
        limit = start + self.deadline
        current = origin
        visited = {origin}
        hops = messages = 0
        while True:
            if current == owner:
                if current == origin:
                    return 1, '', 0, 0, 0
                messages += 1
                time += self.delays[current][origin]
                if time > limit:
                    return 0, 'timeout', hops, self.deadline, messages
                if self.up[time // 1000][origin]:
                    return 1, '', hops, time - start, messages
                return 0, 'reply', hops, time - start, messages
            moved = False
            attempts = 0
            for nxt in self.next_hops(current, key, visited):
                attempts += 1
                if attempts > self.retries + 1:
                    break
                messages += 1
                visited.add(nxt)
                arrives = time + self.delays[current][nxt]
                if arrives > limit:
                    return 0, 'timeout', hops, self.deadline, messages
                if self.up[arrives // 1000][nxt]:
                    current, time = nxt, arrives
                    hops += 1
                    moved = True
                    break
                time += self.timeout
                if time >= limit:
                    return 0, 'timeout', hops, self.deadline, messages
                self.forget(current, nxt)
            if not moved:
                return 0, 'routing', hops, min(time, limit) - start, messages


def pp_link(adj, a, b, delay):
    adj[a][b] = delay
    adj[b][a] = delay


def pp_unlink(adj, a, b):
    adj[a].pop(b, None)
    adj[b].pop(a, None)


def pp_walk(node, adj, active, rng, bootstrap, steps):
    """Случайный обход по графу от соседа узла: почти случайный узел, а не сосед соседа."""
    messages = 0
    current = rng.choice(list(adj[node])) if adj[node] else rng.choice(bootstrap)
    for _ in range(steps):
        if not active[current] or not adj[current]:
            break
        messages += 2
        current = rng.choice(list(adj[current]))
    return current, messages


def pp_fill(node, adj, active, rng, bootstrap, target, steps=6):
    """Добор соседей случайным обходом; найденный узел проверяется на доступность."""
    messages = 0
    for _ in range(8):
        if len(adj[node]) >= target:
            break
        peer, walk = pp_walk(node, adj, active, rng, bootstrap, steps)
        messages += walk
        if peer == node or peer in adj[node]:
            continue
        if not active[peer]:
            messages += 1
            continue
        messages += 2
        pp_link(adj, node, peer, rng.randint(1, 4))
    return messages


def pp_repair(node, adj, active, rng, bootstrap, target):
    """Фоновая проверка соседей узла: ping/pong живым, удаление мёртвых, добор до target."""
    messages = 0
    for peer in list(adj[node]):
        if active[peer]:
            messages += 2
        else:
            messages += 1
            pp_unlink(adj, node, peer)
    return messages + pp_fill(node, adj, active, rng, bootstrap, target)


def pp_join(node, adj, active, rng, bootstrap, target):
    """Возврат узла: старые соседи как кэш адресов, при их отсутствии — bootstrap-узлы."""
    cache = list(adj[node])
    for peer in cache:
        pp_unlink(adj, node, peer)
    rng.shuffle(cache)
    messages = 0
    for peer in cache:
        if len(adj[node]) >= target:
            break
        if not active[peer]:
            messages += 1
            continue
        messages += 2
        pp_link(adj, node, peer, rng.randint(1, 4))
    if not adj[node]:
        boot = [p for p in bootstrap if p != node]
        rng.shuffle(boot)
        for peer in boot:
            if len(adj[node]) >= target:
                break
            if not active[peer]:
                messages += 1
                continue
            messages += 2
            pp_link(adj, node, peer, rng.randint(1, 4))
    return messages


def ping_pong(origin, owner, start, adj, up, ttl, deadline):
    """Волновой поиск по графу: дубликаты отбрасываются получателем, ответ PONG идёт обратно по цепочке родителей."""
    if origin == owner:
        return 1, '', 0, 0, 0
    limit = start + deadline
    queue = []
    parent = {}
    seen = {origin}
    messages = 0
    for peer, delay in adj[origin].items():
        messages += 1
        if start + delay <= limit:
            heappush(queue, (start + delay, 1, origin, peer, delay))
    found = None
    while queue:
        arrival, hops, sender, node, delay = heappop(queue)
        if node in seen or not up[arrival // 1000][node]:
            continue
        seen.add(node)
        parent[node] = (sender, delay)
        if node == owner and found is None:
            found = (arrival, hops)
        if hops < ttl:
            for peer, link in adj[node].items():
                if peer == sender:
                    continue
                messages += 1
                if arrival + link <= limit:
                    heappush(queue, (arrival + link, hops + 1, node, peer, link))
    if found is None:
        return 0, 'ttl', 0, deadline, messages
    arrival, hops = found
    node, t = owner, arrival
    while node != origin:
        sender, delay = parent[node]
        messages += 1
        t += delay
        node = sender
        if t > limit:
            return 0, 'timeout', hops, deadline, messages
        if not up[t // 1000][node]:
            return 0, 'reply', hops, deadline, messages
    return 1, '', hops, t - start, messages


def experiment(c, seed, scenario, world):
    ids, delays, neighbors, workload = world
    n, window_s = c['nodes'], c['window_s']
    ring = 1 << c['node_id_bits']
    up, joins_by_sec = availability(c, seed, scenario)
    rng = random.Random(seed + 300_000)
    pastry = Pastry(c, ids, delays, up, rng)
    adj = [dict(peers) for peers in neighbors]
    pp_period = c['ping_pong_repair_s']
    pp_phase = [rng.randrange(pp_period) for _ in range(n)]
    target = c['ping_pong_degree']
    bootstrap = pastry.bootstrap
    ttl, deadline = c['ping_pong_ttl'], c['lookup_timeout_ms']
    windows = defaultdict(lambda: [0, 0, 0, 0, 0])
    lookups = []
    current = 0
    dynamic_owner = c.get('owner_model', 'dynamic') == 'dynamic'
    everyone = [True] * n

    def advance_to(target_sec):
        nonlocal current
        while current <= target_sec and current < c['duration_s']:
            active = up[current]
            p_msgs = pp_msgs = 0
            for node in joins_by_sec.get(current, ()):
                p_msgs += pastry.join_node(node, current, rng)
                pp_msgs += pp_join(node, adj, active, rng, bootstrap, target)
            p_msgs += pastry.maintenance_tick(current, rng)
            slot = current % pp_period
            for node in range(n):
                if active[node] and pp_phase[node] == slot:
                    pp_msgs += pp_repair(node, adj, active, rng, bootstrap, target)
            window = windows[current // window_s]
            window[0] += sum(active)
            window[1] += sum(len(r.contacts) for r, on in zip(pastry.routes, active) if on)
            window[2] += p_msgs
            window[3] += sum(len(adj[i]) for i in range(n) if active[i])
            window[4] += pp_msgs
            current += 1

    for index, (time, key, source) in enumerate(workload):
        second = time // 1000
        advance_to(second)
        active = up[second]
        origin = source
        while not active[origin]:
            origin = (origin + 1) % n
        owner = find_live_owner(ids, key, active if dynamic_owner else everyone, ring)
        results = (
            ('Pastry', pastry.lookup(origin, key, owner, time)),
            ('ping-pong', ping_pong(origin, owner, time, adj, up, ttl, deadline)),
        )
        for algorithm, (success, reason, hops, latency, messages) in results:
            lookups.append((scenario, seed, algorithm, index, time, f'{key:032x}', owner, origin,
                            success, reason, hops, latency, messages))

    advance_to(c['duration_s'] - 1)
    state_rows = [(scenario, seed, window, *values) for window, values in sorted(windows.items())]
    final = None
    if scenario == 'stable':
        final = ([len(r.contacts) for r in pastry.routes], [len(peers) for peers in adj])
    return lookups, state_rows, final


def build_world(c, seed):
    rng = random.Random(seed)
    n, bits = c['nodes'], c['node_id_bits']
    ids = sorted(rng.getrandbits(bits) for _ in range(n))
    assert len(set(ids)) == n
    delays, neighbors, edges = graph_delays(n, rng, c['ping_pong_degree'])
    duration = c['duration_s'] * 1000
    workload = []
    for index in range(c['requests']):
        lo, hi = index * duration // c['requests'], (index + 1) * duration // c['requests']
        key = rng.getrandbits(bits)
        workload.append((rng.randrange(lo, hi), key, rng.randrange(n)))
    info = {'edges': edges, 'max_delay_ms': max(map(max, delays))}
    return ids, delays, neighbors, workload, info


def run_task(task):
    c, seed, scenario = task
    ids, delays, neighbors, workload, info = build_world(c, seed)
    lookups, state_rows, final = experiment(c, seed, scenario, (ids, delays, neighbors, workload))
    print(f'{seed} {scenario}: {len(workload)} paired requests', flush=True)
    return seed, info, lookups, state_rows, final


def main(config, output, jobs):
    c = json.loads(config.read_text(encoding='utf-8'))
    assert c['duration_s'] % c['window_s'] == 0
    assert c['window_s'] % c['maintenance_s'] == 0
    assert c['node_id_bits'] % 4 == 0
    output.mkdir(parents=True, exist_ok=True)
    tasks = [(c, seed, scenario) for seed in c['seeds'] for scenario in SCENARIOS]
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(run_task, tasks))
    runtime = {}
    with gzip.open(output / 'lookups.csv.gz', 'wt', encoding='utf-8', newline='') as lookup_file, (
        output / 'maintenance.csv'
    ).open('w', encoding='utf-8', newline='') as maintenance_file:
        records, state = csv.writer(lookup_file), csv.writer(maintenance_file)
        records.writerow(FIELDS)
        state.writerow(('scenario', 'seed', 'window', 'active_node_seconds',
                        'pastry_entry_seconds', 'pastry_maintenance_messages',
                        'pp_entry_seconds', 'pp_maintenance_messages'))
        for seed, info, lookups, state_rows, final in results:
            records.writerows(lookups)
            state.writerows(state_rows)
            run = runtime.setdefault(str(seed), info)
            if final:
                run['stable_pastry_state'], run['stable_pp_state'] = final
    (output / 'run.json').write_text(json.dumps(runtime, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'config.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'data')
    parser.add_argument('--jobs', type=int, default=os.cpu_count() or 1)
    args = parser.parse_args()
    main(args.config, args.output, args.jobs)
