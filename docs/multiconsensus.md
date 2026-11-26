# ForkRisk multi-consensus research extension

## Architecture and baseline

The original Go CLI, dashboard, scenario YAML, event engine, fork detector, feature pipeline, trained models and outputs are preserved. The original engine uses a deterministic directed ring with cross-links, separate delay and churn streams, local longest-chain views, and one jittered network-wide proposal. Its transaction pool is a global count. The original labels use future fork episodes by proposal window, and its Go classifier pipeline compares logistic regression and random forest against baselines. Those historical labels and measurements remain available under the original paths.

The new Python harness matches five adapters on a transaction-level clock. Its Nakamoto adapter ports the single proposer, jitter, next-three-node gossip, missing-parent handling and longest-chain policy. Differences include tie-breaking by simulator block ID, explicit transaction identities, branch-aware inclusion, recovery traffic, and a fixed observation cutoff. The harness reference and Go production baseline should therefore be reported as different measurements. The Go baseline replication script compares hashes for 30 archived seeds. The local seed-1 production command independently reproduced 9,000 post-warm-up blocks, 41 fork episodes, 8,052 stale blocks, and goodput of 1.066614 tx/s. The new metrics use different denominators and observation policies.

```mermaid
flowchart TD
  A["Paired scenario and seed"] --> B["Transaction and uptime traces"]
  A --> C["Link delay, egress and loss"]
  B --> D["Discrete-event clock"]
  C --> D
  D --> E["Consensus adapters"]
  E --> F["Observer, votes and chain views"]
  F --> G["Raw checkpoints"]
  G --> H["Seed-level statistics and figures"]
  G --> I["Causal telemetry and future labels"]
  I --> J["Grouped model fitting and held-out evaluation"]
```

| Module | Responsibility |
|---|---|
| `research/design.py` | Immutable presets and protocol-independent arrival and uptime traces |
| `research/simulator.py` | Discrete-event scheduler, endpoint delivery, byte queues, packet loss, partition gates and transaction accounting |
| `research/protocols.py` | Local chain and certificate state machines |
| `research/run.py` | Matrix orchestration, Windows-compatible processes and atomic per-run checkpoints |
| `research/learning.py` | Feature construction, holdout splits, model selection, calibration, and evaluation |
| `research/publication.py` | Episode and run summaries, statistical analysis, plots and captions |
| `research/replicate_legacy.py` | Independent 30-seed verification of historical Go baseline logs |

To extend the harness, implement a factory that accepts the shared simulator and exposes `start`, `telemetry`, `canonical_transactions`, and `metrics`. The adapter schedules local actions and delivers protocol events through `send` or `multicast`.

## Protocol assumptions

| Adapter | Proposals and fork choice | Observer finality |
|---|---|---|
| Nakamoto reference | Uniform proposer, one jittered global opportunity, local longest chain with deterministic ties | Six descendant blocks |
| Stochastic PoW | Poisson superposition with conditional per-miner rate proportional to hash share. Global expected inter-proposal interval is base interval × scheduled difficulty. It alternates between 0.65 and 1.35 in 15 s epochs. Work adds across ancestors. | Six descendant blocks, which operationalizes a depth threshold and can roll back |
| Chain-based PoS | Fixed slots, categorical stake lottery, secondary eligibility in 12% of slots, longest branch with deterministic ties | Four descendant blocks. No Ethereum voting gadget, slashing, checkpoints or economic finality |
| PBFT-style | Rotating equal-weight primary. Pre-prepare distributes a block, prepare gathers local votes, and commit gathers a second quorum. View change carries the highest prepared certificate supplied by the quorum. | Observer commits a certificate for one block and advances its height |
| Tendermint-style | Weighted rotating proposer, local prevote and precommit, retained lock across rounds, lock switching with a higher-round certificate, nil prevotes and round timeout. Uses the shared certificate-based round synchronization abstraction. | Strictly more than 2/3 of modeled voting power delivers a commit certificate |

BFT quorums use `floor(2W/3)+1` with fixed total weight `W`. Weight-based quorum intersection, authenticated voter identity and honest single-vote behavior are explicit assumptions. The implementation treats digital identities and transmitted certificates as trusted simulator objects. A fault-injected view-0 primary can send two candidate block IDs to different replicas and faulty replicas withhold their votes. Chain faulty leaders skip opportunities and refrain from relaying. The matrix measures these behaviors, not adaptive Byzantine strategies, signature forgery, double spending, selfish mining, stake borrowing or adversarial timing. Tendermint-style rounds share a simplified view-change/catch-up engine with PBFT. Production PBFT and CometBFT additionally require full state transfer, checkpoint and certificate validation, formally specified pacemakers and liveness assumptions. An offline honest node and a faulty node both reduce available quorum, but represent different modeled mechanisms. 

The Byzantine case compares 1/7 and 3/7 faulty nodes. Under those configurations, PoW has 1/7 and 3/7 faulty hash share; PoS has the same stake shares because the Byzantine scenario holds stake uniform; PBFT gives each node one vote; Tendermint gives nodes 0 and 4 two votes, yielding faulty voting shares 2/9 and 4/9. The concentration scenario instead sets one miner/validator to 40% or 70% while holding the remainder equally distributed. It changes opportunity allocation with zero fault-injected leaders. The HHI is computed from shares rather than node count.

## Experimental design and units

Severe scenarios are listed under `cases` in `results/experiment_manifest.json`. Standard uses 100 s and 30 independent seeds; full uses 150 s and 50 seeds; quick uses 50 s and 3 seeds. There are 29 scenario-level cases including baseline, with concentration applicable only to PoW and PoS. The observed bundle uses standard. Each matched seed produces the same arrivals and uptime trace within a scenario. Link random streams are independent from proposer and workload streams. Protocols issue different transmissions, so link random draws at identical wall-clock times need not coincide. The network models a common underlying link environment with directed ring application gossip for the chain protocols and direct fanout for BFT quorum traffic. This difference is part of the measured stack, so communication and throughput differences cannot be attributed exclusively to fork-choice logic.

Transactions arrive via a Poisson process and become globally visible to proposers; blocks carry at most 16 explicit transaction IDs. Local link latency is lognormal around the configured mean. Packet loss is per transmission, and egress bandwidth serializes each sender's outgoing data, including retries. Partitions separate a fixed half of the membership beginning at 30% of run time and ending at 46% or 66%. Dynamic cases change link latency during the corresponding window. Churn uses alternating exponential up and down times. There is no execution CPU, fee market, independent transaction gossip, real cryptographic cost or Internet trace calibration. Simulated on-wire byte counts use explicit message and transaction sizes and do not measure host traffic, energy or hardware cost.

### Metric definitions

| Metric | Definition |
|---|---|
| Included TPS | Unique transactions on the observer's terminal chain divided by duration |
| Finalized goodput | Unique transactions that crossed the observer's protocol-specific confirmation threshold divided by duration. Chain confirmations may later roll back. |
| Latency | Elapsed time from arrival to first observer inclusion or confirmation, as indicated. Summaries condition on having completed the event by cutoff. |
| Completion/backlog | Offered transactions reaching first observer confirmation by cutoff, and remaining unique transactions |
| Fork/stale | Chain sibling proposals beyond the first child per parent divided by proposals, and noncanonical proposals at observer cutoff divided by proposals |
| Reorganization | A local tip switch that removes prior branch blocks, counted across nodes, with removed depth |
| Timeout/stall | Count of observer BFT timeouts, irrespective of eventual recovery. Common service starvation is measured separately. |
| No finality | Run indicator recording zero observer confirmations. This is a failure to finish transactions in the simulation window. |
| Safety checks | Chain observer confirmation rollback; BFT observations of conflicting certified blocks at one height. These distinct values are reported separately. |
| Node-view disagreement | Sampled fraction of tips different from the most common tip, including offline nodes with stale views |
| Recovery | Delay from partition healing to the first further observer finalization. The censored flag marks runs without progress before cutoff. |
| Communication | Per-node transmissions except self-delivery; bytes include transmitted-but-dropped messages; per-transaction metrics are missing for runs with no confirmations. |

Bootstrap confidence intervals resample independent seed-level outcomes. Paired Wilcoxon tests use matched seeds with valid values in both protocols. Friedman tests use complete common-seed rows for the methods with defined metrics. Holm correction controls each metric's pairwise comparison family across the scenario matrix. Matched rank-biserial effects give direction and magnitude in addition to mean/median paired differences. Marginal bootstrap intervals are descriptive and conditional latency metrics can reward a model that completes only its easiest transactions. Put completion and goodput next to latency. For zero-confirmation cases, treat latency as missing. Inspection of generated results does not constitute formal safety or liveness verification.

## Risk targets and evaluation

At each whole-second tick after 12 s, the observer records backlog, time since finalization, node-view disagreement, availability, modeled quorum share, egress queue delay and trailing counters. Counters are backward differences over 1 s and 5 s. The shared instability target is the *onset* of a spell with an offered-unfinalized backlog and at least 8 s without fresh confirmed transactions. This is a service-level target, with deterministic and probabilistic finality kept distinct by their adapter policy. Active episodes are excluded with state available at forecast time. Labels cover events strictly after observation through the chosen horizon, with right-censoring when the horizon exceeds the trace. Other forecast targets are transactions first exceeding a 12 s confirmation deadline, fork formation, local reorganization, and BFT timeout. The 3, 6 and 12 s horizon sweep is separate from the main model selection.

A fixed seed assignment separates training, calibration, threshold selection and test. All protocols and scenarios corresponding to a given seed stay together. GroupKFold chooses hyperparameters on training data, with scaling and one-hot encoding fit inside the estimator pipeline. A deterministic within-seed training subsample bounds search cost; the selected estimator refits on all training rows. Class weighting handles imbalance. Logistic calibration uses calibration seeds; the F1 cutoff uses different validation seeds. The candidate family includes logistic regression, a decision tree, random forest, Extra Trees and histogram gradient boosting. No sequence model is trained; there are many overlapping rows but only 30 seed groups. Candidate random-search budgets are intentionally modest and alternative boosting libraries were not benchmarked. The leave-one-protocol-out evaluation omits that protocol from training, calibration and threshold selection, and also holds out its evaluation seeds. Unseen protocol identity encodes to all zeros. F1 and recall are threshold-dependent and pooled AP depends on event prevalence. Always inspect per-protocol results alongside prevalence. Interventions or actions to mitigate forecast risks are outside this experiment.

Permutation importance is measured on held-out windows and is predictive, not causal. Model AP under feature ablations measures contribution of telemetry families in a re-trained model. Current gap is strongly related to the future threshold; removing that feature and reporting the effect helps quantify that dependence. The diagnostic table compares the selected model with a calibrated confirmation timer, a two-signal confirmation control, and a prevalence-only reference. A four-family Shapley explanation uses all coalitions of declared feature groups, marginalizing over a fixed background from the training seeds. Correlations and physically implausible feature combinations can influence this attribution. Subsequent work should test on network/topology shifts beyond the current synthetic suite. Current leave-one-protocol-out experiments use familiar scenario families and do not test deployment transfer.

## Windows PowerShell

Install Python 3.12 (64-bit), with its launcher, and Go 1.25.1 or later for the original CLI. From the extracted project directory:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-research.txt
.\.venv\Scripts\python.exe -m unittest discover -s research/tests -v
go test ./... -count=1
.\.venv\Scripts\python.exe -m research.replicate_legacy --workers 4 --out legacy_replication.csv
.\.venv\Scripts\python.exe -m research.run --mode quick --workers 4
.\.venv\Scripts\python.exe -m research.run --mode standard --workers 6 --out reproduced_results
.\.venv\Scripts\python.exe -m research.run --mode full --workers 6 --out full_results
.\.venv\Scripts\python.exe -m research.analysis --out reproduced_results --skip-ml
```

Quick skips ML model fitting due to its three-group budget. Re-running a simulation command with identical parameters and output path reuses matching completed checkpoints. Checkpoints use atomic writes and simulator source hashes. Training uses cached simulation results but retrains when invoked. Use distinct output folders for different presets and avoid concurrent writers targeting the same output folder. Original dashboard and demo instructions remain in the root README. For a demonstration, score a held-out checkpoint while retaining its observed labels for review:

```powershell
$TestSeed = (Get-Content .\results\processed_data\split_manifest.json | ConvertFrom-Json).test[0]
$Trace = ".\results\raw_data\runs\combined_2_pow_{0:D3}.json.gz" -f $TestSeed
.\.venv\Scripts\python.exe -m research.forecast $Trace --csv .\forecast_demo.csv
```

Commands use Windows-native Python and Go; runtime verification for this bundle was performed on Linux.
