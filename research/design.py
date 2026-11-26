"""Immutable, paired experimental configurations and exogenous traces."""
from dataclasses import dataclass, replace
from random import Random


@dataclass(frozen=True)
class Case:
    name: str = 'baseline'
    level: int = 0
    nodes: int = 7
    latency: float = .05
    propagation: float = .08
    arrival: float = 9
    interval: float = 1
    downtime: float = .01
    bandwidth: int = 150_000
    loss: float = 0
    partition: bool = False
    dynamic: float = 1
    faulty: int = 0
    concentration: float = 0
    duration: int = 100
    capacity: int = 16


PROTOCOLS = ('nakamoto', 'pow', 'pos', 'pbft', 'tendermint')
CHAINS = PROTOCOLS[:3]
LEVELS = {
    'latency': [{'latency': .18}, {'latency': .42}],
    'propagation': [{'propagation': .24}, {'propagation': .58}],
    'load': [{'arrival': 19}, {'arrival': 35}],
    'proposal_rate': [{'interval': .7}, {'interval': .4}],
    'churn': [{'downtime': .12}, {'downtime': .28}],
    'congestion': [{'bandwidth': 19_000}, {'bandwidth': 7_000}],
    'loss': [{'loss': .07}, {'loss': .19}],
    'partition': [{'partition': True}, {'partition': True}],
    'size': [{'nodes': 10}, {'nodes': 16}],
    'byzantine': [{'faulty': 1}, {'faulty': 3}],
    'combined': [{'latency': .14, 'loss': .05, 'downtime': .09},
                 {'latency': .30, 'loss': .13, 'downtime': .20}],
    'dynamic': [{'dynamic': 4}, {'dynamic': 9}],
    'recovery': [{'partition': True, 'dynamic': 3}, {'partition': True, 'dynamic': 7}],
    'concentration': [{'concentration': .4}, {'concentration': .7}],
}


def cases(duration):
    yield Case(duration=duration)
    for name, levels in LEVELS.items():
        for level, parameters in enumerate(levels, 1):
            yield replace(Case(duration=duration), name=name, level=level, **parameters)


def traces(case, seed):
    arrivals = []
    demand = Random((seed << 8) + 13)
    time = demand.expovariate(case.arrival)
    while time <= case.duration:
        arrivals.append(time)
        time += demand.expovariate(case.arrival)
    outages = []
    for node in range(case.nodes):
        source = Random((seed << 16) + node + 512)
        start = source.expovariate(1 / 12)
        while start < case.duration and case.downtime:
            end = start + source.expovariate((1 - case.downtime) / (12 * case.downtime))
            outages.extend([(start, node, False), (end, node, True)])
            start = end + source.expovariate(1 / 12)
    return arrivals, outages
