"""Apply a saved instability model to telemetry from a selected simulation checkpoint."""
import argparse
import gzip
import json
from pathlib import Path

import joblib

from .learning import calibrate, probabilities, samples


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('checkpoint',type=Path)
    cli.add_argument('--model',type=Path,
                     default=Path('results/ml_comparison/artifacts/unified_instability_6.joblib'))
    cli.add_argument('--csv',type=Path,default=Path('forecast_demo.csv'))
    args = cli.parse_args()
    with gzip.open(args.checkpoint,'rt',encoding='utf-8') as file:
        run = json.load(file)
    frame = samples(run,args.checkpoint.name)
    artifact = joblib.load(args.model)
    prob = probabilities(artifact['model'],frame,artifact['features'])
    out = frame[['time','protocol','at_risk','instability_6']].copy()
    out['probability'] = calibrate(artifact['calibrator'],prob)
    out.loc[~out.at_risk,'probability'] = float('nan')
    out['alarm'] = out.probability.ge(artifact['threshold'])
    out.to_csv(args.csv,index=False)
    print(f'Wrote {len(out)} forecasts to {args.csv}; {out.alarm.sum()} crossing the validation cutoff.')


if __name__ == '__main__':
    main()
