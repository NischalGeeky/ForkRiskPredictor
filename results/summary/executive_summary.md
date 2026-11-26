# Experimental summary

4,170 discrete-event runs used 30 paired seeds per applicable configuration. The simulator clock stopped at 100 s.

## Baseline

| Protocol | Goodput (tx/s) | Mean run p95 (s) | Messages/finalized tx |
|---|---:|---:|---:|
| Nakamoto | 8.43 | 7.65 | 4.89 |
| PBFT | 8.97 | 1.38 | 14.63 |
| PoS | 8.60 | 5.62 | 5.04 |
| PoW | 8.43 | 13.93 | 5.29 |
| Tendermint | 8.98 | 1.36 | 14.63 |

## Risk forecasting

The unified six-second model selected by grouped CV was **Gradient boosting**. On held-out seeds, average precision was 0.742 (prevalence 0.054), F1 0.662, recall 0.694, and Brier score 0.025. Leave-one-protocol-out AP ranged from 0.556 to 0.869. Read the attribution and subset tables alongside base rates before comparing these scores.
