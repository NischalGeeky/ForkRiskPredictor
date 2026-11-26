import dataclasses
from pathlib import Path
import tempfile
import unittest

import pandas as pd

from research.design import Case, PROTOCOLS, cases, traces
from research.learning import HISTORY, STATE, samples, split_groups
from research.protocols import BFT, Chain, protocol_factory
from research.run import run_job, source_digest
from research.simulator import Simulation


class SimulationTests(unittest.TestCase):
    def simulate(self, protocol, **kwargs):
        return Simulation(dataclasses.replace(Case(), **kwargs), 8, protocol).run(protocol_factory(protocol))

    def test_accounting_and_reproducibility(self):
        for protocol in PROTOCOLS:
            result = self.simulate(protocol,duration=35)
            self.assertEqual(result,self.simulate(protocol,duration=35))
            self.assertGreater(result['metrics']['goodput'],0)
            self.assertEqual(result['timeline'][-1]['offered']-result['timeline'][-1]['finalized'],
                             result['metrics']['backlog'])
            self.assertTrue(all(delay >= 0 for delay in result['finality']))
            self.assertLessEqual(result['metrics']['completion'],1)
            self.assertGreater(result['metrics']['messages'],0)

    def test_trace_independence_from_protocol(self):
        expected = traces(Case(),19)
        for protocol in PROTOCOLS:
            self.assertEqual(Simulation(Case(),19,protocol).arrivals,expected[0])
        self.assertNotEqual(traces(Case(),20),expected)

    def test_pow_competing_blocks_and_orphan_validation(self):
        simulator = Simulation(Case(duration=25),2,'pow')
        protocol = Chain(simulator,'pow')
        protocol.propose(0,1.5)
        protocol.propose(1,.8)
        protocol.propose(1,.5)
        self.assertEqual(protocol.tips[:2],[1,3])
        protocol.accept(0,1,(3,0))
        self.assertNotIn(3,protocol.known[0])
        protocol.accept(0,1,(2,0))
        self.assertIn(3,protocol.known[0])
        self.assertEqual(protocol.tips[0],1)
        self.assertEqual(len(simulator.events['fork']),1)
        protocol.propose(1,.8)
        protocol.accept(0,1,(4,0))
        self.assertEqual(protocol.tips[0],4)
        self.assertEqual(simulator.reorg_depth,[1])

    def test_bft_quorum_and_phases(self):
        for name in ('pbft','tendermint'):
            s = Simulation(Case(duration=10),1,name)
            p = BFT(s,name)
            self.assertFalse(p.quorum_of(range(3)))
            self.assertTrue(p.quorum_of(range(5)))
            output = s.run(lambda _:p)
            for key,decision in p.decisions.items():
                if isinstance(key,tuple):
                    _, height = key
                    view, block, signers = decision
                    self.assertTrue(p.quorum_of(signers))
                    self.assertEqual(p.decisions[height],block)
                    for voter in signers:
                        self.assertIn(voter,p.certificates[height,view,block,'prepare'])
            self.assertGreater(output['metrics']['goodput'],0)

    def test_tendermint_rejects_proposal_conflicting_with_lock(self):
        s = Simulation(Case(duration=20),1,'tendermint')
        p = BFT(s,'tendermint')
        r = p.nodes[6]
        old = s.make(0,set())
        new = s.make(0,set())
        r.view = 1
        r.lock = (0,old,(0,1,2,3,4))
        changes = tuple((node,(0,(-1,()))) for node in range(5))
        p.receive(6,p.leader(1,1),('proposal',1,1,new,(-1,(),changes)))
        self.assertNotIn(1,r.incoming)
        self.assertEqual(r.lock[1],old)

    def test_faults_stall_or_recover(self):
        for protocol in ('pbft','tendermint'):
            blocked = self.simulate(protocol,duration=40,faulty=3)
            self.assertEqual(blocked['metrics']['goodput'],0)
            self.assertGreater(blocked['metrics']['stall_count'],0)
            tolerant = self.simulate(protocol,duration=45,faulty=1)
            self.assertGreater(tolerant['metrics']['goodput'],0)
            self.assertEqual(tolerant['metrics']['violations'],0)

    def test_partition_and_recovery(self):
        s = Simulation(Case(duration=45,name='partition',partition=True,level=2),5,'pbft')
        self.assertTrue(s.isolated(1,6,s.partition_start+.1))
        self.assertFalse(s.isolated(1,6,s.heal+.1))
        result = s.run(protocol_factory('pbft'))
        self.assertIsNotNone(result['metrics']['recovery'])
        self.assertGreater(result['metrics']['stall_count'],0)
        self.assertEqual(result['metrics']['violations'],0)
        split = [row['finalized'] for row in result['timeline']
                 if s.partition_start+2 <= row['time'] < s.heal]
        self.assertEqual(len(set(split)),1)

    def test_atomic_checkpoint_and_reuse(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'raw_data/runs').mkdir(parents=True)
            job = (Case(duration=15),'pos',2,root,source_digest())
            path = run_job(job)
            mtime = path.stat().st_mtime_ns
            self.assertEqual(path,run_job(job))
            self.assertEqual(mtime,path.stat().st_mtime_ns)
            path.write_bytes(b'partial')
            self.assertGreater(run_job(job).stat().st_size,7)


class PredictionTests(unittest.TestCase):
    def test_group_disjoint_and_complete(self):
        groups = split_groups(30)
        flat = [seed for fold in groups.values() for seed in fold]
        self.assertEqual(len(set(flat)),30)
        self.assertEqual(len(flat),30)

    def test_censoring_and_no_future_feature_use(self):
        s = Simulation(Case(duration=45),13,'pow')
        result = s.run(protocol_factory('pow'))
        result['design'] = {'protocol':'pow','seed':13}
        before = samples(result,'test')
        for row in result['timeline']:
            if row['time'] >= 26:
                for key in (*STATE,*HISTORY):
                    row[key] += 500
        result['events']['instability'] = [25,26,27]
        after = samples(result,'test')
        columns = list(STATE) + [f'{key}_{lag}s' for key in HISTORY for lag in (1,5)]
        pd.testing.assert_frame_equal(before.loc[before.time<=25,columns],
                                      after.loc[after.time<=25,columns])
        self.assertTrue(after.loc[after.time>33,'instability_12'].isna().all())
        self.assertEqual(after.loc[after.time.eq(24),'instability_3'].iloc[0], 1)
        self.assertEqual(after.loc[after.time.eq(25),'instability_3'].iloc[0], 0)


if __name__ == '__main__':
    unittest.main()
