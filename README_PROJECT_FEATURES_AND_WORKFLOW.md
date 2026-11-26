# ForkRisk — Project Features and Workflow

## Abstract-ready project description

ForkRisk is a discrete-event framework for comparing blockchain consensus under controlled network disturbances and forecasting impending service instability. It extends an existing Go project that studied forks and chain reorganizations with a simplified Nakamoto longest-chain model. The extension adds a matched experimental harness for five protocol models, transaction-level evaluation, and machine learning that forecasts a common instability event across chain-based and quorum-based consensus. The original simulator, dashboard, scenario files, and forecast tools remain available. The original production-baseline event logs were reproduced for all 30 archived seeds.

## 1. Research problem and objectives

Chain-based systems can continue producing blocks during network disruption while different nodes build on conflicting histories. Quorum-based systems can instead stop committing when participants cannot gather enough votes. A comparison based only on fork rate would miss that distinction. ForkRisk measures service continuity, confirmation delay, recovery, and communication as well as protocol-specific stability indicators.

The project asks three main questions. How does each protocol model respond to similar disturbances? Which trade-offs emerge among finalized throughput, latency, and message overhead? Can recent telemetry warn that the service is about to stop confirming transactions, including on a protocol absent from training?

## 2. What was preserved and what was added

| Component | Original project | Research extension |
|---|---|---|
| Simulation | Go discrete-event engine, local longest-chain selection, block gossip, forks and reorgs | Matched Python experiment harness with five protocol adapters and shared workload and transport models |
| Transaction accounting | Global pending-transaction count | Explicit transaction IDs support branch-aware inclusion and unique observer confirmation counts |
| Forecasting | Fork prediction with Go logistic regression and random forest | Protocol-specific, unified, and unseen-protocol forecasts with seed-disjoint evaluation |
| Evidence | Archived scenarios, production metrics, models, and dashboard | Checkpointed scenario matrix, run-level inference, model artifacts, and publication exports |

The original Go baseline and the harness's Nakamoto reference have different experimental settings and accounting conventions. The Go replication establishes backward compatibility. The Nakamoto adapter provides the matched reference for the new comparisons.

## 3. Consensus models

| Model | How it progresses | Confirmation rule |
|---|---|---|
| Simplified Nakamoto | A single jittered network-wide opportunity selects a proposer. Nodes gossip blocks and adopt the longest locally known chain with deterministic ties. | Six descendant blocks |
| Stochastic PoW | Exponential mining races represent hash power. Difficulty controls the expected inter-proposal interval and work per block. Nodes adopt the chain with the greatest cumulative work. | Six descendant blocks |
| Chain-based PoS | Fixed slots select proposers proportionally to stake. Occasional secondary eligibility introduces competing proposals. Nodes resolve them by longest-chain selection. | Four descendant blocks |
| PBFT-style | An equal-weight rotating primary issues a pre-prepare. Replicas gather prepare and commit quorums. View changes carry prepared-certificate information. | Observer commit certificate |
| Tendermint-style | Weighted proposers and voters use proposal, prevote, and precommit stages, with locking, higher-round certificates, and timeout-driven rounds. | Observer commit certificate with strictly more than two-thirds of configured voting power |

For BFT, the simulator models authenticated identities and quorum evidence as trusted objects. Fault-injected BFT leaders can send competing proposals, and faulty replicas withhold votes. Faulty chain participants skip opportunities and refrain from relaying. The Tendermint-style and PBFT-style adapters share simplified synchronization and catch-up logic. The PoS model represents chain-based staking principles and has no Ethereum finality gadget. Chain confirmations remain reversible in the model.

## 4. End-to-end workflow

1. **Configure scenarios and seeds.** Choose a preset and specify node count, offered load, latency, propagation delay, proposal interval, bandwidth, loss, availability, partition timing, and fault or concentration parameters where applicable.
2. **Generate shared exogenous inputs.** For each scenario and seed, the harness generates the same transaction arrivals and node uptime trace across applicable protocols. Transport uses a common event clock, sender bandwidth queues, and link conditions. Chain gossip and BFT fanout follow their respective dissemination patterns.
3. **Run each protocol.** Nodes propose blocks and receive simulated messages. Chain adapters update local tips and record reorganizations. BFT adapters gather local votes, advance through rounds or views, and finalize once the observer receives valid quorum evidence.
4. **Measure service at a designated observer.** Record inclusion, first confirmation, backlog, delay, and network messages. Capture branches and rollback depth for chain models, and timeouts and conflicting certified decisions for BFT models. Persist per-second telemetry and event timestamps in compressed per-run checkpoints.
5. **Build forecasting examples.** Form causal features from current state and trailing counters, including confirmation gaps, backlog, recent proposals, disagreement, participation, and queue activity. Label future events at 3, 6, and 12 seconds. Exclude rows without enough observation time for a complete future horizon.
6. **Train and evaluate.** Keep every row from a seed in one group, including its observations across scenarios and protocols. Use grouped cross-validation for candidate selection, separate seed groups for probability calibration and threshold selection, and untouched seed groups for final evaluation.
7. **Publish evidence.** Aggregate independent runs, calculate paired effects and confidence intervals, export figures and plotting CSVs, and write the results index and summary.

### Common and protocol-specific forecast targets

The common target is **the onset of confirmation starvation**. A new episode begins when there are offered transactions waiting to be confirmed and at least eight seconds have elapsed since the observer last confirmed fresh transactions. Windows in an active episode are excluded from the onset task. Additional targets cover upcoming forks, reorganizations, BFT timeouts, and missed 12-second confirmation deadlines.

The model families are logistic regression, decision tree, random forest, Extra Trees, and histogram gradient boosting. The evaluation compares pooled training across protocols, one specialist per protocol, and leave-one-protocol-out transfer. The latter excludes the target protocol and holds out test seeds. The pipeline uses class weighting, grouped randomized tuning, validation thresholds, calibration, feature ablation, permutation importance, and grouped Shapley attribution.

## 5. Experiment coverage and reproducibility

The standard run used 100 simulated seconds per run, 29 scenario-level cases, and 30 paired seeds. The cases cover baseline, link latency, propagation delay, load, proposal rate, churn, congestion, loss, partitioning, network size, faulty nodes, combined stress, dynamic conditions, recovery, and power or stake concentration. The fourteen disturbance families have two levels. Concentration applies to PoW and PoS. Quick mode uses three seeds for pipeline verification. The full preset supports 50 seeds and 150 simulated seconds.

From the extracted project directory in Windows PowerShell with Python 3.12 installed:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-research.txt
.\.venv\Scripts\python.exe -m unittest discover -s research/tests -v
.\.venv\Scripts\python.exe -m research.run --mode quick --workers 4
.\.venv\Scripts\python.exe -m research.run --mode standard --workers 6 --out reproduced_results
```

Go 1.25.1 or later supports the preserved Go CLI and tests. The bundled execution was verified on Linux. See [the methodology](docs/multiconsensus.md) for the original baseline replication command, full preset, and a saved-model demonstration.

## 6. Guide for writing the report

| Report section | Material to use |
|---|---|
| Introduction | The difference between forks and loss of finalization, the motivation for matched conditions, and the three research questions |
| System design | Protocol-model table, shared simulation workflow, and the distinction between the original and extended harness |
| Methodology | Experiment matrix, observer metric definitions, paired seeds, and forecast pipeline |
| Related work | [Consensus literature and contribution](docs/consensus_literature.md) |
| Results and discussion | [Results and observations](README_RESULTS_AND_OBSERVATIONS.md) |
| Reproducibility appendix | [Methodology](docs/multiconsensus.md), [experiment manifest](results/experiment_manifest.json), and [results guide](results/README.md) |

The project contribution is the combined evaluation design: matched stress scenarios, protocol-appropriate confirmation rules, and an observer-facing instability forecast that applies to both chain-based and quorum-based models. The literature review supports positioning this contribution without making a claim of research priority.
