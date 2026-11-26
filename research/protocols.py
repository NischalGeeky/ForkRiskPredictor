"""Protocol adapters for the matched experimental harness."""
from collections import defaultdict
from dataclasses import dataclass, field



def weights(nodes, concentration):
    first = concentration or 1 / nodes
    return [first] + [(1 - first) / (nodes - 1)] * (nodes - 1)


class Chain:
    def __init__(self, sim, kind):
        self.s = sim
        self.kind = kind
        n = sim.case.nodes
        self.power = weights(n, sim.case.concentration if kind != 'nakamoto' else 0)
        self.tips = [0] * n
        self.known = [{0} for _ in range(n)]
        self.pending = [defaultdict(list) for _ in range(n)]
        self.score = [0.]
        self.used = [frozenset()]
        self.children = defaultdict(int)
        self.settled = []
        self.depth = 6 if kind != 'pos' else 4

    def start(self):
        self.s.schedule(.01, self.reschedule_mining if self.kind == 'pow' else self.tick)
        self.s.schedule(2, self.sync)

    def tick(self):
        s = self.s
        interval = s.case.interval
        # Independent exponential miner races are equivalent to the marked
        # superposition below. Difficulty is a shared time-epoch schedule.
        difficulty = (1.35 if int(s.now / 15) % 2 else .65) if self.kind == 'pow' else 1
        leader = s.rng.choices(range(s.case.nodes), self.power)[0]
        if s.online[leader] and leader not in s.faulty:
            self.propose(leader, difficulty)
        if self.kind == 'pow':
            epoch = (int(s.now / 15) + 1) * 15
            at = s.now + s.rng.expovariate(1 / (interval * difficulty))
            if at >= epoch:
                s.schedule(epoch, self.reschedule_mining)
                return
        elif self.kind == 'pos':
            at = s.now + interval
            # Two separately drawn eligible proposers in occasional slots.
            if s.rng.random() < .12:
                alternative = s.rng.choices(range(s.case.nodes), self.power)[0]
                if alternative != leader and s.online[alternative] and alternative not in s.faulty:
                    self.propose(alternative, 1)
        else:
            at = s.now + interval * s.rng.uniform(.9, 1.1)
        s.schedule(at, self.tick)

    def reschedule_mining(self):
        s = self.s
        epoch_index = int(s.now / 15)
        difficulty = 1.35 if epoch_index % 2 else .65
        at = s.now + s.rng.expovariate(1 / (s.case.interval * difficulty))
        epoch = (epoch_index + 1) * 15
        s.schedule(min(at, epoch), self.tick if at < epoch else self.reschedule_mining)

    def propose(self, leader, work):
        s = self.s
        parent = self.tips[leader]
        block = s.make(parent, self.used[parent], work)
        self.score.append(self.score[parent] + work)
        self.used.append(self.used[parent].union(s.blocks[block].transactions))
        if self.children[parent]:
            s.record('fork')
        self.children[parent] += 1
        self.accept(leader, leader, (block, 0))

    def peers(self, node):
        return [(node+i) % self.s.case.nodes for i in (1, 2, 3)]

    def send_block(self, node, block):
        s = self.s
        s.multicast(node, (block, 0), 220+240*len(s.blocks[block].transactions),
                    self.accept, self.peers(node))

    def accept(self, node, source, message):
        s = self.s
        block, _ = message
        if node in s.faulty or block in self.known[node] or block <= 0 or block >= len(s.blocks):
            return
        data = s.blocks[block]
        if data.parent not in self.known[node]:
            if block not in self.pending[node][data.parent]:
                self.pending[node][data.parent].append(block)
            return
        self.known[node].add(block)
        s.counts['delivered'] += int(node != source)
        old = self.tips[node]
        if (self.score[block], -block) > (self.score[old], -old):
            self.tips[node] = block
            new_path = set(s.ancestry(block))
            depth = 0
            for ancestor in s.ancestry(old):
                if ancestor in new_path:
                    break
                depth += 1
            if depth:
                s.record('reorg')
                s.reorg_depth.append(depth)
            if node == s.observer:
                self.update_observer(block)
        self.send_block(node, block)
        for child in self.pending[node].pop(block, ()):
            self.accept(node, source, (child, 0))

    def update_observer(self, block):
        s = self.s
        path = list(s.ancestry(block))[::-1]
        s.observe(block)
        committed = path[:-self.depth]
        if self.settled and committed[:len(self.settled)] != self.settled:
            if path[:len(self.settled)] != self.settled:
                s.counts['violations'] += 1
                self.settled = self.settled[:next(
                    (i for i, pair in enumerate(zip(self.settled, path)) if pair[0] != pair[1]),
                    min(len(self.settled), len(path)))]
        for finalized in committed[len(self.settled):]:
            s.finalize(finalized)
            self.settled.append(finalized)

    def sync(self):
        s = self.s
        for node, tip in enumerate(self.tips):
            if not s.online[node] or node in s.faulty:
                continue
            for block in list(s.ancestry(tip))[:3]:
                self.send_block(node, block)
            # Peers request missing parents using simulated transport.
            for parent in list(self.pending[node])[:8]:
                for peer in range(s.case.nodes):
                    if parent in self.known[peer] and peer != node and s.online[peer]:
                        s.send(node, peer, parent, 84, self.answer_request)
                        break
        s.schedule(s.now + 3, self.sync)

    def answer_request(self, node, source, block):
        s = self.s
        if block in self.known[node]:
            s.send(node, source, (block, 0), 220+240*len(s.blocks[block].transactions), self.accept)

    def canonical_transactions(self):
        return self.used[self.tips[self.s.observer]]

    def telemetry(self):
        s = self.s
        return 1-max(self.tips.count(x) for x in set(self.tips))/len(self.tips), sum(
            w for i, w in enumerate(self.power) if s.online[i])

    def metrics(self):
        s = self.s
        count = len(s.blocks)-1
        return dict(fork_rate=len(s.events['fork']) / max(1, count),
                    stale_rate=1-s.blocks[self.tips[s.observer]].height/count if count else None,
                    reorg_count=len(s.reorg_depth),
                    reorg_mean=sum(s.reorg_depth)/len(s.reorg_depth) if s.reorg_depth else None,
                    reorg_max=max(s.reorg_depth, default=0), stall_count=None,
                    faulty_share=sum(self.power[i] for i in s.faulty),
                    concentration_hhi=sum(w*w for w in self.power))


@dataclass
class Replica:
    tip: int = 0
    height: int = 1
    view: int = 0
    opened: float = 0
    incoming: dict = field(default_factory=dict)
    votes: dict = field(default_factory=lambda: defaultdict(dict))
    prepare: set = field(default_factory=set)
    commit: set = field(default_factory=set)
    proposed: set = field(default_factory=set)
    voted_proposals: dict = field(default_factory=dict)
    changing: set = field(default_factory=set)
    lock: tuple = (-1, 0, ())
    used: set = field(default_factory=set)


class BFT:
    """Local vote delivery, certificate-based view changes, and commit catch-up."""
    def __init__(self, sim, kind):
        self.s = sim
        self.kind = kind
        self.nodes = [Replica() for _ in range(sim.case.nodes)]
        n = sim.case.nodes
        self.power = [1] * n if kind == 'pbft' else [1 + int(i % 4 == 0) for i in range(n)]
        self.quorum = (2 * sum(self.power)) // 3 + 1
        self.certificates = {}
        self.decisions = {}
        self.proposals = {}

    def leader(self, height, view):
        index = height - 1 + view
        if self.kind == 'pbft':
            return index % len(self.nodes)
        choices = [node for node, power in enumerate(self.power) for _ in range(power)]
        return choices[index % len(choices)]

    def quorum_of(self, voters):
        return sum(self.power[i] for i in voters) >= self.quorum

    def start(self):
        for node in range(len(self.nodes)):
            self.s.schedule(.01, self.enter, node, 1, 0)
        self.s.schedule(1.0, self.relay)

    def active(self, node):
        return self.s.online[node] and node not in self.s.faulty

    def emit(self, node, phase, height, view, block=0, proof=()):
        size = 112
        if phase in ('proposal', 'decision'):
            size += 200 + 240*len(self.s.blocks[block].transactions)
        size += 40 * len(proof)
        self.s.multicast(node, (phase, height, view, block, proof), size, self.receive)

    def enter(self, node, height, view):
        r = self.nodes[node]
        s = self.s
        if r.height != height or view < r.view:
            return
        r.view = view
        r.opened = s.now
        timeout = max(.70, s.case.interval * 1.18) * (1 + .22 * min(view, 7))
        s.schedule(s.now + timeout, self.timeout, node, height, view)
        if not self.active(node):
            if node in s.faulty and s.online[node] and not view and node == self.leader(height, view):
                self.equivocate(node)
            return
        if view:
            lock_view, block, voters = r.lock
            self.emit(node, 'change', height, view, block, (lock_view, voters))
        self.try_propose(node)
        self.advance(node)

    def equivocate(self, node):
        """A faulty first leader sends distinct valid-looking proposals and withholds votes."""
        s = self.s
        r = self.nodes[node]
        primary = s.make(r.tip, r.used)
        included = s.blocks[primary].transactions
        exclusion = r.used.union(included[:1])
        alternative = s.make(r.tip, exclusion)
        for peer in range(s.case.nodes):
            block = primary if peer % 2 else alternative
            s.send(node, peer, ('proposal', r.height, 0, block, (-1, (), ())),
                   312+240*len(s.blocks[block].transactions), self.receive)

    def timeout(self, node, height, view):
        r = self.nodes[node]
        if (height, view) != (r.height, r.view):
            return
        s = self.s
        if node == s.observer:
            s.record('stall')
        if self.kind == 'tendermint' and self.active(node) and view not in r.prepare:
            r.changing.add(view)
            self.emit(node, 'nil_prevote', height, view)
            s.schedule(s.now + .28, self.next_view, node, height, view)
        else:
            self.next_view(node, height, view)

    def next_view(self, node, height, view):
        r = self.nodes[node]
        if (r.height, r.view) == (height, view):
            self.enter(node, height, view + 1)

    def try_propose(self, node):
        r = self.nodes[node]
        s = self.s
        view, height = r.view, r.height
        if node != self.leader(height, view) or view in r.proposed:
            return
        changes = r.votes['change', view]
        if view and not self.quorum_of(changes):
            return
        r.proposed.add(view)
        strongest = max(((p[0], b, p[1]) for b, p in changes.values()),
                        default=(-1, 0, ()))
        prepared, block, signers = strongest
        if block == 0:
            block = s.make(r.tip, r.used)
        proof = (prepared, signers, tuple(sorted(changes.items())))
        self.proposals[height, view] = (block, proof)
        self.emit(node, 'proposal', height, view, block, proof)

    def check_prepare(self, height, view, block, voters):
        return (view >= 0 and block > 0 and self.quorum_of(voters)
                and set(voters) <= self.certificates.get((height, view, block, 'prepare'), set()))

    def receive(self, node, source, message):
        s = self.s
        r = self.nodes[node]
        phase, height, view, block, proof = message
        if not self.active(node):
            return
        s.counts['delivered'] += int(node != source)
        if phase == 'decision':
            if (height == r.height and s.blocks[block].parent == r.tip
                    and self.quorum_of(proof)
                    and set(proof) <= self.certificates.get((height, view, block, 'commit'), set())):
                self.decide(node, height, view, block, proof)
            return
        if height != r.height or view < r.view:
            return
        if phase == 'change':
            lock_view, voters = proof
            if block and not self.check_prepare(height, lock_view, block, voters):
                return
            r.votes['change', view][source] = (block, proof)
            if view == r.view:
                self.try_propose(node)
            return
        if phase == 'proposal':
            if (source != self.leader(height, view) or s.blocks[block].parent != r.tip
                    or s.blocks[block].height != height or view in r.voted_proposals
                    or view in r.changing):
                return
            prepared, voters, changes = proof
            if view:
                change_voters = dict(changes)
                if not self.quorum_of(change_voters):
                    return
                # Change messages are authenticated simulator messages. A new
                # primary must carry the highest prepared certificate it saw.
                strongest = max((p[0], b, p[1]) for b, p in change_voters.values())
                if strongest[0] >= 0 and strongest != (prepared, block, voters):
                    return
            lock_view, lock_block, _ = r.lock
            if lock_block not in (0, block) and not (
                prepared > lock_view and self.check_prepare(height, prepared, block, voters)
            ):
                return
            r.incoming[view] = block
        elif phase == 'nil_prevote':
            r.votes[phase, view][source] = True
            if view == r.view and view in r.changing and self.quorum_of(r.votes[phase, view]):
                self.next_view(node, height, view)
                return
        elif phase in ('prepare', 'commit'):
            r.votes[phase, view, block][source] = True
        if view == r.view:
            self.advance(node)

    def cast(self, node, phase, block):
        r = self.nodes[node]
        self.certificates.setdefault((r.height, r.view, block, phase), set()).add(node)
        self.emit(node, phase, r.height, r.view, block)

    def advance(self, node):
        r = self.nodes[node]
        view = r.view
        block = r.incoming.get(view)
        if block is None or view in r.changing:
            return
        if view not in r.prepare:
            r.prepare.add(view)
            r.voted_proposals[view] = block
            self.cast(node, 'prepare', block)
        prepared = tuple(sorted(r.votes['prepare', view, block]))
        if self.quorum_of(prepared) and view not in r.commit:
            r.commit.add(view)
            r.lock = (view, block, prepared)
            self.cast(node, 'commit', block)
        committed = tuple(sorted(r.votes['commit', view, block]))
        if view in r.commit and self.quorum_of(committed):
            self.decide(node, r.height, view, block, committed)
            self.emit(node, 'decision', r.height - 1, view, block, committed)

    def decide(self, node, height, view, block, certificate):
        s = self.s
        r = self.nodes[node]
        if height in self.decisions and self.decisions[height] != block:
            s.counts['violations'] += 1
        self.decisions.setdefault(height, block)
        r.tip = block
        r.height += 1
        r.used.update(s.blocks[block].transactions)
        r.view = 0
        r.lock = (-1, 0, ())
        r.incoming.clear()
        r.votes.clear()
        r.prepare.clear()
        r.commit.clear()
        r.proposed.clear()
        r.voted_proposals.clear()
        r.changing.clear()
        self.decisions.setdefault((node, height), (view, block, certificate))
        if node == s.observer:
            s.round_times.append(s.now - r.opened)
            s.observe(block)
            s.finalize(block)
        s.schedule(max(s.now + .01, r.opened + s.case.interval),
                   self.enter, node, r.height, 0)

    def relay(self):
        s = self.s
        for node, r in enumerate(self.nodes):
            if not self.active(node):
                continue
            if r.view:
                view, block, voters = r.lock
                self.emit(node, 'change', r.height, r.view, block, (view, voters))
                self.try_propose(node)
                self.advance(node)
            proposal = self.proposals.get((r.height, r.view))
            if proposal and self.leader(r.height, r.view) == node:
                self.emit(node, 'proposal', r.height, r.view, *proposal)
            block = r.voted_proposals.get(r.view)
            if block:
                self.emit(node, 'prepare', r.height, r.view, block)
                if r.view in r.commit:
                    self.emit(node, 'commit', r.height, r.view, block)
            for other, peer in enumerate(self.nodes):
                if peer.height < r.height:
                    view, block, proof = self.decisions[node, peer.height]
                    s.send(node, other, ('decision', peer.height, view, block, proof),
                           312 + 240*len(s.blocks[block].transactions)+40*len(proof), self.receive)
        s.schedule(s.now + 1, self.relay)

    def canonical_transactions(self):
        return self.nodes[self.s.observer].used

    def telemetry(self):
        tips = [r.tip for r in self.nodes]
        return 1-max(tips.count(x) for x in set(tips))/len(tips), sum(
            p for i, p in enumerate(self.power) if self.s.online[i])/sum(self.power)

    def metrics(self):
        return dict(fork_rate=None, stale_rate=None, reorg_count=None,
                    reorg_mean=None, reorg_max=None, stall_count=len(self.s.events['stall']),
                    faulty_share=sum(self.power[i] for i in self.s.faulty)/sum(self.power),
                    concentration_hhi=sum((w/sum(self.power))**2 for w in self.power))


def protocol_factory(name):
    if name in ('nakamoto', 'pow', 'pos'):
        return lambda sim: Chain(sim, name)
    if name in ('pbft', 'tendermint'):
        return lambda sim: BFT(sim, name)
    raise ValueError(name)
