"""Load completed checkpoints, produce analysis data and run downstream stages."""
import argparse
import gzip
import json
from pathlib import Path

import pandas as pd

from .learning import learn, samples


def load(root):
    manifest = json.loads((root/'experiment_manifest.json').read_text(encoding='utf-8'))
    rows, frame, depths, delays = [], [], [], []
    for relative in manifest['checkpoints']:
        with gzip.open(root/relative,'rt',encoding='utf-8') as file:
            run = json.load(file)
        design = run['design']
        if design['source'] != manifest['simulator_sha256']:
            raise ValueError(f'Stale checkpoint: {relative}')
        row = dict(scenario=design['case']['name'], level=design['case']['level'],
                   protocol=design['protocol'], seed=design['seed'], run=Path(relative).name)
        rows.append(dict(**row, **run['metrics']))
        frame.append(samples(run, row['run']))
        if design['case']['name'] in ('baseline','partition','combined'):
            delays.extend(dict(**row, latency_s=value) for value in run['finality'])
        depths.extend(dict(**row, depth=value) for value in run['reorg_depth'])
    metrics = pd.DataFrame(rows)
    assert not metrics.duplicated(['scenario','level','protocol','seed']).any()
    return manifest, metrics, pd.concat(frame, ignore_index=True), pd.DataFrame(delays), pd.DataFrame(depths)


def write_eda(root, frame, metrics):
    eda = frame.merge(metrics[['run','scenario','level']],on='run',validate='many_to_one')
    labels = [f'{target}_{horizon}' for target in ('instability','delay','fork','reorg','stall')
              for horizon in (3,6,12)]
    by_design = eda.groupby(['protocol','scenario','level'])[labels]
    by_design.agg(['count','sum','mean']).to_csv(root/'processed_data/label_support_by_design.csv')
    eda[['backlog','gap','disagreement','quorum','online','egress_ms','finalized_5s',
         'offered_5s','stalls_5s','forks_5s','reorgs_5s']].describe().to_csv(
             root/'processed_data/telemetry_summary.csv')

def analyze(root, skip_ml=False):
    (root/'processed_data').mkdir(exist_ok=True)
    (root/'ml_comparison').mkdir(exist_ok=True)
    manifest, metrics, frame, delays, depths = load(root)
    metrics.to_csv(root/'processed_data/run_metrics.csv', index=False)
    frame.to_csv(root/'processed_data/forecast_samples.csv.gz', index=False,
                 float_format='%.6g', compression={'method':'gzip','compresslevel':4})
    if not skip_ml:
        learn(frame, root, manifest['seed_count'])
    write_eda(root, frame, metrics)
    from .publication import publish
    publish(root, metrics, delays, depths, manifest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=Path('results'))
    parser.add_argument('--skip-ml', action='store_true')
    args = parser.parse_args()
    analyze(args.out, args.skip_ml)
