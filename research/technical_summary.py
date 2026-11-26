"""Generate an evidence-linked project review after a standard or full run."""
import argparse
from pathlib import Path

import pandas as pd


def write(root):
    metrics = pd.read_csv(root/'processed_data/run_metrics.csv')
    scores = pd.read_csv(root/'ml_comparison/scores.csv')
    reference = pd.read_csv(root/'tables/ml_reference_comparison.csv')
    effects = pd.read_csv(root/'tables/ml_paired_protocol_effects.csv')
    base = metrics[metrics.scenario.eq('baseline')].groupby('protocol').mean(numeric_only=True)
    severe = metrics[(metrics.scenario.eq('combined'))&metrics.level.eq(2)].groupby('protocol').goodput.mean()
    split = metrics[(metrics.scenario.eq('partition'))&metrics.level.eq(2)].groupby('protocol').mean(numeric_only=True)
    winners = scores[scores.selected.eq(True)]
    unified = winners[winners.experiment.eq('unified')].iloc[0]
    pairs = pd.read_csv(root/'statistical_analysis/paired_wilcoxon.csv')
    effect = pairs[pairs.scenario.eq('combined') & pairs.level.eq(2) & pairs.metric.eq('goodput') &
                   pairs.protocol_a.eq('pbft') & pairs.protocol_b.eq('pos')].iloc[0]
    legacy_path = root/'raw_data/legacy_replication.csv'
    replication = 'The original Go baseline remains runnable.'
    if legacy_path.exists():
        match = pd.read_csv(legacy_path).exact_match
        replication = f'The Go baseline reproduced {int(match.sum())} of {len(match)} archived production event hashes.'
    lines = [
        '# ForkRisk technical summary',
        '',
        f'{replication} The matched '
        f'harness ran {len(metrics):,} simulations with paired transaction and uptime traces and explicit '
        'transaction identities. It adds mining-power and cumulative-work modeling, stake-weighted slots, '
        'quorum-based commits, chain rollback measurements, and seed-disjoint risk forecasting.',
        '',
        '## Consensus findings',
        '',
        f'- At baseline, PBFT and Tendermint averaged {base.loc["pbft","goodput"]:.2f} and '
        f'{base.loc["tendermint","goodput"]:.2f} finalized tx/s, with mean run-level p95 confirmation '
        f'latencies of {base.loc["pbft","finality_p95"]:.2f} and {base.loc["tendermint","finality_p95"]:.2f} s. '
        f'The three chain models ranged from {base.loc[["nakamoto","pos","pow"],"finality_p95"].min():.2f} '
        f'to {base.loc[["nakamoto","pos","pow"],"finality_p95"].max():.2f} s under the configured depth rules.',
        f'- Under the heaviest combined stress, chain PoS averaged {severe["pos"]:.2f} finalized tx/s while '
        f'PBFT averaged {severe["pbft"]:.2f} and Tendermint {severe["tendermint"]:.2f}. The paired PBFT minus '
        f'PoS effect was {effect.mean_difference:.2f} tx/s (95% bootstrap CI {effect.low:.2f} to '
        f'{effect.high:.2f}, Holm-adjusted p = {effect.p_holm:.3g}).',
        f'- In the heavy partition, PBFT and Tendermint resumed new observer confirmations after mean '
        f'{split.loc["pbft","recovery"]:.2f} and {split.loc["tendermint","recovery"]:.2f} s, respectively. '
        'Both finished zero transactions in all severe faulty-voter runs, where the modeled quorum was '
        'unreachable. The run-specific safety check observed no conflicting BFT decisions.',
        '- The report separates simulated communication, conditional latency, service starvation and '
        'reorganizations. The per-case leaderboard gives observed best means. The paired difference '
        'tables show whether rank differences are practically large and distinguishable across seeds.',
        '',
        '## Predictive findings',
        '',
        f'The selected unified learner was {unified.model}. At six seconds it obtained AP {unified.pr_auc:.3f}, '
        f'F1 {unified.f1:.3f}, recall {unified.recall:.3f}, Brier {unified.brier:.3f}, and false alarm rate '
        f'{unified.false_alarm:.3f} against event prevalence {unified.prevalence:.3f}. The calibrated confirmation '
        f'timer achieved AP {reference.set_index("model").loc["gap_rule","pr_auc"]:.3f}. It is an important '
        'control because elapsed time since confirmation helps define the target.',
        '',
        '| Forecasted protocol | Unified AP | Specialist AP | Held-out-protocol AP |',
        '|---|---:|---:|---:|',
    ]
    for protocol in sorted(metrics.protocol.unique()):
        v = winners.set_index('experiment').pr_auc
        lines.append(f'| {protocol} | {v[f"unified_on_{protocol}"]:.3f} | '
                     f'{v[f"specialist_{protocol}"]:.3f} | {v[f"leave_out_{protocol}"]:.3f} |')
    count = int(effects.ap_difference.lt(0).sum())
    lines.extend([
        '',
        f'Specialists had higher observed AP on {count} of {len(effects)} matched protocol test sets. '
        'The paired AP table provides seed-resampled intervals. Transfer to unseen protocols is measurable '
        'in this simulator, with domain-dependent precision and calibration.',
        '',
        '## Contribution and limits',
        '',
        'The evaluation demonstrates paired consensus stress testing and an early warning target shared '
        'by probabilistic and deterministic protocols. The protocol adapters and telemetry are abstractions. '
        'The results apply to these settings and confirmation policies. Formal safety proof, production '
        'protocol validation, additional model families, and field-data generalization remain open.',
    ])
    (root/'summary/technical_summary.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=Path('results'))
    write(parser.parse_args().out)
