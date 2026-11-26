# ForkRisk — Results and Observations

## 1. Evidence and evaluation setup

The standard experiment ran **4,170 simulations across 139 applicable protocol and scenario-level configurations**, with **30 paired seeds per configuration** and 100 simulated seconds per run. For each matched comparison, transaction arrivals and node availability were held constant by seed. Each run was one statistical unit. The original Go production-baseline replication was a separate verification exercise. All 30 archived event-log SHA-256 hashes matched.

Finalized goodput counts unique transactions crossing the observer's configured confirmation threshold per simulated second. The threshold is six descendant blocks for Nakamoto and PoW, four for chain PoS, and a commit certificate for the BFT models. Chain confirmation counts register first threshold crossings even if those confirmations later roll back. Report latency alongside the completion rate because p95 contains only transactions that completed before the cutoff.

## 2. Baseline performance

| Protocol | Mean finalized goodput (tx/s) | Mean run-level p95 finality (s) | Mean messages per finalized transaction | Mean completion |
|---|---:|---:|---:|---:|
| Nakamoto | 8.43 | 7.65 | 4.89 | 93.1% |
| PoW | 8.43 | 13.93 | 5.29 | 93.0% |
| PoS | 8.60 | 5.62 | 5.04 | 94.9% |
| PBFT | 8.97 | 1.38 | 14.63 | 99.1% |
| Tendermint-style | 8.98 | 1.36 | 14.63 | 99.2% |

Under baseline conditions, the BFT adapters reached the observer's confirmation criterion faster and completed more offered transactions within the window. They sent roughly three times as many messages per finalized transaction as the chain models. The latency difference reflects both the modeled protocols and their confirmation rules. The PoW result includes the variability of stochastic proposals, which contributes to a longer wait to accumulate descendants. Use [the run summary table](results/tables/consensus_comparison.csv) for the full comparison.

## 3. Network stress, recovery, and scaling

| Condition | Observed result | How to interpret it |
|---|---|---|
| Severe combined stress | PoS 6.26 finalized tx/s, Nakamoto 5.83, PoW 5.20, PBFT 1.49, Tendermint-style 1.04 | With simultaneous latency, loss, and churn, the chain models retained more observer goodput. The BFT phases depend on timely delivery to a quorum. |
| Severe faulty participation | With 3 of 7 fault-injected participants, both BFT models finalized zero transactions in all 30 runs. PoS averaged 3.16 tx/s. | Honest voting power was below quorum for both BFT configurations. This is a measured liveness failure under the specified fault model. |
| Heavy temporary partition | PBFT and Tendermint-style finalized a fresh transaction after mean 0.40 and 0.44 s from healing. Their run-wide goodput was 8.15 and 8.10 tx/s. | The first confirmation after healing measures restart. It does not measure how long the backlog took to clear. |
| Network grows from 7 to 16 nodes | PBFT rose from 14.63 to 81.16 messages per finalized transaction. Tendermint-style rose from 14.63 to 82.16. At 16 nodes, chain models used 11.20–12.52. | With the tested load, goodput can stay nearly flat while the network pays much more per confirmation. BFT direct fanout is part of the measured stack. |

The paired comparison under severe combined stress put **PoS ahead of PBFT by 4.77 tx/s**, with a paired bootstrap 95% interval of **4.20–5.26 tx/s** and Holm-adjusted Wilcoxon **p = 0.000431**. The effect gives the practical size of the difference. The adjusted p-value accounts for the pairwise testing family. [Paired tests and effects](results/statistical_analysis/paired_wilcoxon.csv)

Across the entire matrix, the observer recorded **74 Nakamoto, 107 PoW, and 147 PoS confirmation rollback observations**, and the BFT check recorded **zero conflicting certified decisions**. These are distinct event types. A BFT service can be unavailable while preserving agreement. Critical claim boundaries include the simulated fault behavior, assumed authenticated identities, and finite observation window. [Per-run metrics](results/processed_data/run_metrics.csv)

For the report, use the [scenario leaderboard](results/tables/observed_goodput_leaders.csv) to identify observed leaders for each severity. Then consult the paired effects before treating a small rank difference as material.

## 4. Forecasting results

### Unified model and forecasting horizon

Grouped validation selected histogram gradient boosting for the six-second unified instability forecast.

| Horizon | Held-out average precision | Held-out F1 |
|---|---:|---:|
| 3 s | 0.836 | 0.769 |
| 6 s | 0.742 | 0.662 |
| 12 s | 0.690 | 0.614 |

At six seconds, positive prevalence was **5.4%**. The model reached **69.4% recall**, a **2.3% false alarm rate** across negative windows, and a **0.025 Brier score**. The calibrated confirmation-timer reference achieved **0.602 average precision** and a **0.032 Brier score**. This control matters because time since the last confirmation helps define the target. Removing that feature lowered AP to **0.692**. The earliest true alarm for each of 572 detected episodes had median lead time **4.5 s**. The lead-time distribution is conditional on detection. [Full scores](results/ml_comparison/scores.csv) · [Reference comparison](results/tables/ml_reference_comparison.csv)

### Unified, specialist, and unseen-protocol comparison

| Test protocol | Unified AP | Specialist AP | Leave-one-protocol-out AP |
|---|---:|---:|---:|
| Nakamoto | 0.565 | 0.534 | 0.575 |
| PoW | 0.621 | 0.619 | 0.556 |
| PoS | 0.597 | 0.618 | 0.560 |
| PBFT | 0.867 | 0.876 | 0.805 |
| Tendermint-style | 0.896 | 0.895 | 0.869 |

The unified model had higher observed AP on Nakamoto, PoW, and Tendermint-style. Specialists led on PoS and PBFT. The paired bootstrap intervals include zero for three of the five protocol differences, so the count of leads gives limited evidence of a general advantage. Transfer to a withheld protocol was measurable, but AP ranged from **0.556 to 0.869** and prevalence differed across protocols. PoW had the lowest leave-one-protocol-out recall, about **0.379**. These results establish transfer across the tested protocol models under familiar scenario families. [Paired ML effects](results/tables/ml_paired_protocol_effects.csv)

At six seconds, separate targets yielded AP **0.797** for forks, **0.828** for reorganizations, **0.951** for BFT timeouts, and **0.996** for transactions crossing the confirmation-delay deadline. Their event definitions, applicable protocol families, and base rates differ. The strong deadline score should be interpreted in light of its relationship to recent confirmation telemetry. [Full scores](results/ml_comparison/scores.csv)

## 5. Figures to cite in a report

| Discussion point | Report-ready figure |
|---|---|
| How baseline goodput and communication differ | [Figure 02 — Baseline goodput](results/report_ready/fig02_baseline_goodput.pdf) and [Figure 06 — Messages per confirmation](results/report_ready/fig06_baseline_messages_per_tx.pdf) |
| How the performance ranking changes under stress | [Figure 35 — Combined stress](results/report_ready/fig35_combined_goodput.pdf) |
| How voting failures and partition recovery differ | [Figure 33 — Faulty participants](results/report_ready/fig33_byzantine_goodput.pdf) and [Figure 50 — Recovery timeline](results/report_ready/fig50_recovery_timeline.pdf) |
| How communication scales with network size | [Figure 25 — Bytes per second by node count](results/report_ready/fig25_size_bytes_per_second.pdf) |
| Whether risk estimates transfer across protocols | [Figure 54 — Unified versus specialist](results/report_ready/fig54_specialist_vs_unified.pdf) and [Figure 58 — Unseen protocols](results/report_ready/fig58_cross_consensus.pdf) |
| How well forecasts discriminate and calibrate | [Figure 59 — ROC, precision–recall, and calibration](results/report_ready/fig59_discrimination_and_calibration.pdf) and [Figure 62 — Warning lead time](results/report_ready/fig62_early_warning.pdf) |

Use the [figure index](results/figure_index.csv) and [report-ready captions](results/report_ready/captions.md) for configuration details, plotting CSVs, and publication captions. The figure numbers above are the artifact's numbers and can be renumbered to match a manuscript.

## 6. Report conclusion and limitations

The experiments show why consensus should be compared on more than one metric. The BFT adapters achieved fast baseline confirmation at higher communication cost, while chain-based PoS preserved more finalized throughput under the heaviest combined disturbance. The forecasting study found useful six-second discrimination over a calibrated confirmation-timer reference, with performance varying across target protocols and forecast horizons.

The findings depend on synthetic workloads, chosen confirmation rules, the message dissemination model, and the modeled participants and faults. The results characterize the specified BFT abstractions and chain protocols. Production compatibility, formal protocol verification, and real-network forecast generalization remain open. The standard preset supplied the reported results. See [project features and workflow](README_PROJECT_FEATURES_AND_WORKFLOW.md) for the methodology and [technical summary](results/summary/technical_summary.md) for the measured findings.
