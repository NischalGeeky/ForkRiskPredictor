"""Additional held-out checks for the fitted unified forecaster."""
from itertools import combinations
import json
from math import factorial

import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, f1_score

from .learning import calibrate, probabilities, score


def diagnostics(root, predictions):
    fields = ['seed','protocol','run','time','at_risk','instability_6','gap','finalized_5s']
    paths = root/'processed_data'
    split = json.loads((paths/'split_manifest.json').read_text(encoding='utf-8'))
    frame = pd.read_csv(paths/'forecast_samples.csv.gz',usecols=fields)
    frame = frame[frame.at_risk & frame.instability_6.notna()]
    unified = predictions[predictions.experiment.eq('unified')]
    joined = unified.merge(frame[['run','time','gap','finalized_5s']],on=['run','time'],validate='one_to_one')
    train = frame[frame.seed.isin(split['train'])]
    cal = frame[frame.seed.isin(split['calibration'])]
    valid = frame[frame.seed.isin(split['validation'])]
    y = joined.actual.to_numpy()
    comparisons = []
    for reference in ('constant_prevalence','gap_rule','gap_and_recent_confirmation'):
        features = ['gap'] if reference=='gap_rule' else ['gap','finalized_5s']
        if reference=='constant_prevalence':
            p = np.full(len(joined),train.instability_6.mean())
            pv = np.full(len(valid),train.instability_6.mean())
        else:
            # Calibrate the monotone timer rule (or the two-signal control)
            # using only calibration seeds.
            if cal.instability_6.nunique()<2:
                continue
            model = LogisticRegression().fit(cal[features],cal.instability_6)
            p = model.predict_proba(joined[features])[:,1]
            pv = model.predict_proba(valid[features])[:,1]
        threshold = max(np.linspace(.02,.98,49),
                        key=lambda cutoff:f1_score(valid.instability_6,pv>=cutoff,zero_division=0))
        comparisons.append(dict(model=reference,threshold=threshold,**score(y,p,threshold)))
    comparisons.append(dict(model='selected_unified',threshold=unified.threshold.iloc[0],
                            **score(y,unified.probability.to_numpy(),unified.threshold.iloc[0])))
    tables = root/'tables'
    pd.DataFrame(comparisons).to_csv(tables/'ml_reference_comparison.csv',index=False)
    rng = np.random.default_rng(163)
    effects = []
    for protocol, pooled in unified.groupby('protocol'):
        specialist = predictions[predictions.experiment.eq(f'specialist_{protocol}')]
        pair = pooled.merge(specialist[['run','time','probability']],on=['run','time'],
                            suffixes=('_unified','_specialist'),validate='one_to_one')
        if pair.empty or pair.actual.nunique()<2:
            continue
        group = {key: np.asarray(indices) for key,indices in pair.groupby('seed').indices.items()}
        pair = pair[['actual','probability_unified','probability_specialist']].to_numpy()
        replicates = []
        keys = list(group)
        for draw in rng.choice(keys,size=(550,len(keys)),replace=True):
            block = pair[np.concatenate([group[key] for key in draw])]
            if np.unique(block[:,0]).size<2:
                continue
            replicates.append(ap_difference(block))
        lo,hi = np.percentile(replicates,[2.5,97.5]) if replicates else (np.nan,np.nan)
        effects.append(dict(protocol=protocol,seed_groups=len(keys),prevalence=pair[:,0].mean(),
                            ap_difference=ap_difference(pair),ci_low=lo,ci_high=hi,
                            bootstrap_valid=len(replicates)))
    pd.DataFrame(effects).to_csv(tables/'ml_paired_protocol_effects.csv',index=False)


def ap_difference(data):
    target,unified,specialist = data.T
    return average_precision_score(target,unified)-average_precision_score(target,specialist)


def grouped_shapley(root):
    """Exact four-player Shapley calculation for a finite background sample.

    A player is a predeclared telemetry family. Coalition values are mean
    calibrated probabilities after substituting the missing groups jointly
    from each sampled training background row.
    """
    artifact = joblib.load(root/'ml_comparison/artifacts/unified_instability_6.joblib')
    features = artifact['features']
    keys = ['seed','time','run','at_risk','instability_6'] + features
    data = pd.read_csv(root/'processed_data/forecast_samples.csv.gz',usecols=keys)
    data = data[data.at_risk & data.instability_6.notna()]
    splits = json.loads((root/'processed_data/split_manifest.json').read_text(encoding='utf-8'))
    background = data[data.seed.isin(splits['train'])].sample(20,random_state=12)
    test = data[data.seed.isin(splits['test'])]
    heldout = test.sample(min(len(test),240),random_state=39)
    named_groups = {
        'Transaction service': [k for k in features if k.startswith(('offered','finalized')) or k in ('backlog','gap')],
        'Network conditions': [k for k in features if k.startswith(('online','egress','messages','bytes','dropped','delivered'))],
        'Consensus activity': [k for k in features if k.startswith(
            ('disagreement','quorum','proposals','forks','reorgs','stalls'))],
        'Protocol identity': ['protocol'],
    }
    assert sorted(x for b in named_groups.values() for x in b) == sorted(features)
    idx = list(range(len(named_groups)))
    names = list(named_groups)
    groups = list(named_groups.values())
    copies = len(background)
    base = pd.concat([background[features]]*len(heldout),ignore_index=True)
    values = {}
    for n in range(len(idx)+1):
        for coalition in combinations(idx,n):
            candidate = base.copy()
            for i in coalition:
                for key in groups[i]:
                    candidate[key] = np.repeat(heldout[key].to_numpy(),copies)
            p = probabilities(artifact['model'],candidate,features)
            values[frozenset(coalition)] = calibrate(artifact['calibrator'],p).reshape(len(heldout),copies).mean(axis=1)
    result = heldout[['run','seed','time','protocol','instability_6']].copy()
    for i,name in enumerate(names):
        contribution = np.zeros(len(heldout))
        for coalition,v in values.items():
            if i not in coalition:
                n = len(coalition)
                coefficient = factorial(n)*factorial(len(idx)-n-1)/factorial(len(idx))
                contribution += coefficient*(values[coalition|{i}]-v)
        result[name] = contribution
    result['expected_probability'] = values[frozenset()]
    result['forecast_probability'] = values[frozenset(idx)]
    assert np.allclose(result[names].sum(axis=1),result.forecast_probability-result.expected_probability)
    result.to_csv(root/'ml_comparison/explainability/grouped_shapley.csv',index=False)
    return result,names
