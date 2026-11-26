# ForkRisk technical summary

The Go baseline reproduced 30 of 30 archived production event hashes. The matched harness ran 4,170 simulations with paired transaction and uptime traces and explicit transaction identities. It adds mining-power and cumulative-work modeling, stake-weighted slots, quorum-based commits, chain rollback measurements, and seed-disjoint risk forecasting.

## Consensus findings

- At baseline, PBFT and Tendermint averaged 8.97 and 8.98 finalized tx/s, with mean run-level p95 confirmation latencies of 1.38 and 1.36 s. The three chain models ranged from 5.62 to 13.93 s under the configured depth rules.
- Under the heaviest combined stress, chain PoS averaged 6.26 finalized tx/s while PBFT averaged 1.49 and Tendermint 1.04. The paired PBFT minus PoS effect was -4.77 tx/s (95% bootstrap CI -5.26 to -4.20, Holm-adjusted p = 0.000431).
- In the heavy partition, PBFT and Tendermint resumed new observer confirmations after mean 0.40 and 0.44 s, respectively. Both finished zero transactions in all severe faulty-voter runs, where the modeled quorum was unreachable. The run-specific safety check observed no conflicting BFT decisions.
- The report separates simulated communication, conditional latency, service starvation and reorganizations. The per-case leaderboard gives observed best means. The paired difference tables show whether rank differences are practically large and distinguishable across seeds.

## Predictive findings

The selected unified learner was Gradient boosting. At six seconds it obtained AP 0.742, F1 0.662, recall 0.694, Brier 0.025, and false alarm rate 0.023 against event prevalence 0.054. The calibrated confirmation timer achieved AP 0.602. It is an important control because elapsed time since confirmation helps define the target.

| Forecasted protocol | Unified AP | Specialist AP | Held-out-protocol AP |
|---|---:|---:|---:|
| nakamoto | 0.565 | 0.534 | 0.575 |
| pbft | 0.867 | 0.876 | 0.805 |
| pos | 0.597 | 0.618 | 0.560 |
| pow | 0.621 | 0.619 | 0.556 |
| tendermint | 0.896 | 0.895 | 0.869 |

Specialists had higher observed AP on 2 of 5 matched protocol test sets. The paired AP table provides seed-resampled intervals. Transfer to unseen protocols is measurable in this simulator, with domain-dependent precision and calibration.

## Contribution and limits

The evaluation demonstrates paired consensus stress testing and an early warning target shared by probabilistic and deterministic protocols. The protocol adapters and telemetry are abstractions. The results apply to these settings and confirmation policies. Formal safety proof, production protocol validation, additional model families, and field-data generalization remain open.
