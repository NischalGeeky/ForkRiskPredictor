"""Discrete-event transport, transaction accounting, and protocol interface."""
from collections import Counter
from dataclasses import dataclass
from functools import partial
from heapq import heappop, heappush
from random import Random
from statistics import mean, median, quantiles

from .design import traces


@dataclass(frozen=True)
class Block:
    parent: int
    height: int
    work: float
    transactions: tuple


class Simulation:
    def __init__(self, case, seed, protocol):
        self.case = case
        self.seed = seed
        self.protocol = protocol
        self.now = 0
        self.queue = []
        self.sequence = 0
        self.rng = Random(seed * 983 + 41)
        self.links = {}
        self.egress = [0.] * case.nodes
        self.online = [True] * case.nodes
        self.faulty = set(range(case.faulty))
        self.observer = case.nodes - 1
        self.counts = Counter()
        self.events = {key: [] for key in ('fork', 'reorg', 'stall', 'delay', 'instability')}
        self.arrivals, outages = traces(case, seed)
        self.available_tx = 0
        self.blocks = [Block(0, 0, 0., ())]
        self.final = {}
        self.included = {}
        self.reorg_depth = []
        self.round_times = []
        self.timeline = []
        self.last_final = 0.
        self.stalled = False
        self.deadlines = 0
        self.partition_start = case.duration * .30
        self.heal = case.duration * (.46 if case.level == 1 else .66)
        self.recovery = None
        for i, at in enumerate(self.arrivals):
            self.schedule(at, self.offer, i)
        for at, node, online in outages:
            self.schedule(at, self.toggle, node, online)
        for time in range(1, case.duration + 1):
            self.schedule(time, self.sample)

    def schedule(self, time, action, *args):
        self.sequence += 1
        heappush(self.queue, (time, self.sequence, action, args))

    def toggle(self, node, state):
        self.online[node] = state

    def offer(self, tx):
        self.available_tx = tx + 1
        self.schedule(self.now + 12, self.deadline, tx)

    def deadline(self, tx):
        self.deadlines += 1
        if tx not in self.final:
            self.record('delay')

    def record(self, event):
        self.events[event].append(self.now)

    def isolated(self, source, dest, now):
        return (self.case.partition and self.partition_start <= now < self.heal
                and (source < self.case.nodes // 2) != (dest < self.case.nodes // 2))

    def send(self, source, dest, message, size, receive):
        if source == dest:
            self.schedule(self.now, receive, dest, source, message)
            return
        if not self.online[source]:
            return
        edge = (source, dest)
        if edge not in self.links:
            self.links[edge] = Random(self.seed * 104729 + source * 257 + dest)
        rng = self.links[edge]
        loss_draw = rng.random()
        jitter = rng.lognormvariate(-.03125, .25)
        factor = self.case.dynamic if self.partition_start <= self.now < self.heal else 1
        start = max(self.now, self.egress[source])
        finish = start + size / self.case.bandwidth
        self.egress[source] = finish
        self.counts['messages'] += 1
        self.counts['bytes'] += size
        if loss_draw < self.case.loss or self.isolated(source, dest, start):
            self.counts['dropped'] += 1
            return
        arrival = finish + factor * self.case.latency * jitter
        if size > 200:
            arrival += self.case.propagation
        self.schedule(arrival, self.deliver, receive, source, dest, message)

    def deliver(self, receive, source, dest, message):
        if self.online[dest] and not self.isolated(source, dest, self.now):
            receive(dest, source, message)
        else:
            self.counts['dropped'] += 1

    def multicast(self, source, message, size, receive, neighbors=None):
        for dest in range(self.case.nodes) if neighbors is None else neighbors:
            self.send(source, dest, message, size, receive)

    def ancestry(self, block):
        while block:
            yield block
            block = self.blocks[block].parent

    def make(self, parent, used, work=1):
        transactions = []
        for tx in range(self.available_tx):
            if tx not in used:
                transactions.append(tx)
                if len(transactions) == self.case.capacity:
                    break
        self.blocks.append(Block(parent, self.blocks[parent].height + 1, work, tuple(transactions)))
        return len(self.blocks) - 1

    def observe(self, tip):
        for block in self.ancestry(tip):
            for tx in self.blocks[block].transactions:
                self.included.setdefault(tx, self.now)

    def finalize(self, block):
        fresh = False
        for tx in self.blocks[block].transactions:
            if tx not in self.final:
                self.final[tx] = self.now
                fresh = True
        if fresh:
            self.last_final = self.now
            if self.case.partition and self.now >= self.heal and self.recovery is None:
                self.recovery = self.now - self.heal

    def sample(self):
        c = self.counts
        disagreement, quorum = self.consensus.telemetry()
        outstanding = self.available_tx - len(self.final)
        gap = self.now - self.last_final
        # Common observer-facing incident: service starvation with outstanding demand.
        incident = outstanding > 0 and gap >= 8 and self.now >= 12
        if incident:
            self.record('instability')
        self.timeline.append(dict(time=self.now, offered=self.available_tx,
                                  finalized=len(self.final), backlog=outstanding,
                                  gap=gap, disagreement=disagreement, quorum=quorum,
                                  online=mean(self.online), messages=c['messages'],
                                  bytes=c['bytes'], dropped=c['dropped'],
                                  proposals=len(self.blocks)-1, delivered=c['delivered'],
                                  forks=len(self.events['fork']), reorgs=len(self.events['reorg']),
                                  stalls=len(self.events['stall']),
                                  egress_ms=1000*mean(max(0, t-self.now) for t in self.egress)))

    def run(self, factory):
        self.consensus = factory(self)
        self.consensus.start()
        while self.queue and self.queue[0][0] <= self.case.duration:
            self.now, _, action, params = heappop(self.queue)
            action(*params)
        return self.summary()

    def summary(self):
        j = self.case.duration
        delays = [t - self.arrivals[tx] for tx, t in self.final.items()]
        stats = dict(
            tps=len(self.consensus.canonical_transactions()) / j,
            goodput=len(self.final) / j,
            finality_mean=mean(delays) if delays else None,
            finality_median=median(delays) if delays else None,
            finality_p95=quantiles(delays, n=100, method='inclusive')[94] if len(delays) > 1 else None,
            inclusion_mean=mean(t-self.arrivals[tx] for tx, t in self.included.items()) if self.included else None,
            block_rate=(len(self.blocks)-1) / j,
            round_mean=mean(self.round_times) if self.round_times else None,
            completion=len(self.final) / max(1, len(self.arrivals)),
            backlog=len(self.arrivals)-len(self.final),
            disagreement=mean(row['disagreement'] for row in self.timeline),
            availability=mean(row['online'] for row in self.timeline),
            messages=self.counts['messages'],
            messages_per_tx=self.counts['messages'] / len(self.final) if self.final else None,
            bytes_per_second=self.counts['bytes'] / j,
            recovery=self.recovery,
            recovery_censored=(self.recovery is None) if self.case.partition else None,
            violations=self.counts['violations'],
            no_finality=int(not self.final),
            deadline_miss_fraction=len(self.events['delay']) / max(1, self.deadlines),
            instability_fraction=len(self.events['instability']) / j,
        )
        stats.update(self.consensus.metrics())
        return dict(metrics=stats, timeline=self.timeline, events=self.events,
                    finality=delays, reorg_depth=self.reorg_depth)
