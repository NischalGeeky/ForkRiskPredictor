"""Group-disjoint risk forecasting with validation-only calibration and cutoffs."""
import json
from pathlib import Path
import warnings

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, average_precision_score, balanced_accuracy_score,
                             brier_score_loss, confusion_matrix, f1_score, matthews_corrcoef,
                             precision_score, recall_score, roc_auc_score)
from sklearn.model_selection import GroupKFold, RandomizedSearchCV
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.tree import DecisionTreeClassifier

HORIZONS = (3, 6, 12)
HISTORY = ('offered', 'finalized', 'messages', 'bytes', 'dropped', 'proposals', 'delivered',
           'forks', 'reorgs', 'stalls')
STATE = ('backlog', 'gap', 'disagreement', 'quorum', 'online', 'egress_ms')
TARGETS = ('instability', 'delay', 'fork', 'reorg', 'stall')


def samples(run, run_id):
    frame = pd.DataFrame(run['timeline'])
    time = frame.time.to_numpy()
    output = frame[list(STATE)].copy()
    for metric in HISTORY:
        for lag in (1, 5):
            output[f'{metric}_{lag}s'] = frame[metric].diff(lag)
    output['online_5s'] = frame.online.rolling(5).mean()
    output['disagreement_5s'] = frame.disagreement.rolling(5).mean()
    output['protocol'] = run['design']['protocol']
    output['run'] = run_id
    output['seed'] = run['design']['seed']
    output['time'] = time
    for target in TARGETS:
        events = np.asarray(run['events'][target])
        if target == 'instability' and len(events):
            events = events[np.r_[True, np.diff(events) > 1.01]]
        index = np.searchsorted(events, time, side='right')
        lead = np.r_[events, np.inf][index] - time
        output[f'{target}_lead'] = np.where(np.isfinite(lead), lead, np.nan)
        for horizon in HORIZONS:
            label = np.where(time+horizon <= time[-1], lead <= horizon, np.nan)
            output[f'{target}_{horizon}'] = label
    # Forecast new starvation episodes; already active episodes are excluded
    # using state visible at decision time, never using the future.
    output['at_risk'] = ~((frame.gap >= 8) & (frame.backlog > 0) & (frame.time >= 12))
    return output[output.time >= 12]


def split_groups(count):
    rng = np.random.default_rng(1451)
    groups = rng.permutation(np.arange(1, count+1))
    if count < 10:
        return dict(train=groups[:1].tolist(), calibration=[], validation=[],
                    test=groups[1:].tolist())
    end_train = int(count*.60)
    end_cal = end_train + max(1, int(count*.10))
    end_val = end_cal + max(1, int(count*.10))
    return dict(train=groups[:end_train].tolist(), calibration=groups[end_train:end_cal].tolist(),
                validation=groups[end_cal:end_val].tolist(), test=groups[end_val:].tolist())


def candidate_models():
    return {
        'Logistic regression': (LogisticRegression(max_iter=350, class_weight='balanced'),
                                 {'C':[.05, .5, 5]}),
        'Decision tree': (DecisionTreeClassifier(class_weight='balanced', random_state=17),
                          {'max_depth':[4, 8, 14], 'min_samples_leaf':[15, 60]}),
        'Random forest': (RandomForestClassifier(n_estimators=48, n_jobs=1, random_state=17,
                                                  class_weight='balanced_subsample'),
                          {'max_depth':[7, 13, None], 'min_samples_leaf':[8, 30]}),
        'Extra trees': (ExtraTreesClassifier(n_estimators=60, n_jobs=1, random_state=17,
                                             class_weight='balanced'),
                         {'max_depth':[7, 14, None], 'min_samples_leaf':[6, 25]}),
        'Gradient boosting': (HistGradientBoostingClassifier(max_iter=80, early_stopping=False,
                                                             random_state=17, class_weight='balanced'),
                              {'learning_rate':[.045, .09, .15], 'max_leaf_nodes':[10, 24]}),
    }


def pipeline(features, estimator):
    numeric = [key for key in features if key != 'protocol']
    parts = [('scale', StandardScaler(), numeric)]
    if 'protocol' in features:
        parts.append(('identity', OneHotEncoder(handle_unknown='ignore', sparse_output=False), ['protocol']))
    return Pipeline([('features', ColumnTransformer(parts)), ('model', estimator)])


def probabilities(model, frame, features):
    return model.predict_proba(frame[features])[:, 1]


def logit(probability):
    p = np.clip(probability, 1e-6, 1-1e-6)
    return np.log(p/(1-p)).reshape(-1, 1)


def calibrate(calibrator, probability):
    if calibrator is None:
        return probability
    return calibrator.predict_proba(logit(probability))[:, 1]


def score(y, p, threshold):
    pred = p >= threshold
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
    return dict(samples=len(y), positives=int(np.sum(y)), prevalence=float(np.mean(y)),
                accuracy=accuracy_score(y, pred), balanced_accuracy=balanced_accuracy_score(y, pred),
                precision=precision_score(y, pred, zero_division=0),
                recall=recall_score(y, pred, zero_division=0), f1=f1_score(y, pred, zero_division=0),
                macro_f1=f1_score(y, pred, labels=[0,1], average='macro', zero_division=0),
                roc_auc=roc_auc_score(y, p) if len(np.unique(y)) == 2 else np.nan,
                pr_auc=average_precision_score(y, p) if len(np.unique(y)) == 2 else np.nan,
                mcc=matthews_corrcoef(y, pred), brier=brier_score_loss(y, p),
                false_alarm=fp/max(1,fp+tn), tn=tn, fp=fp, fn=fn, tp=tp)


def learn(frame, root, seed_count):
    splits = split_groups(seed_count)
    (root/'processed_data'/'split_manifest.json').write_text(json.dumps(splits, indent=2), encoding='utf-8')
    if seed_count < 10:
        return
    from threadpoolctl import threadpool_limits
    with threadpool_limits(limits=1):
        fit_experiments(frame, root, splits)


def fit_experiments(frame, root, splits):
    from sklearn.base import clone
    candidates = candidate_models()
    base_features = list(STATE) + [f'{m}_{lag}s' for m in HISTORY for lag in (1,5)]
    base_features += ['online_5s','disagreement_5s', 'protocol']
    rows, predictions, importance, leads, learning = [], [], [], [], []
    artifacts = root/'ml_comparison'/'artifacts'
    artifacts.mkdir(parents=True, exist_ok=True)

    def execute(name, target='instability', horizon=6, selected=None, unseen=None,
                feature_set=base_features, tune_all=False, save=False, group_limit=None):
        label = f'{target}_{horizon}'
        data = frame[frame[label].notna()]
        if target == 'instability':
            data = data[data.at_risk]
        if selected is not None:
            data = data[data.protocol.isin(selected)]
        pieces = {key: data[data.seed.isin(groups)] for key, groups in splits.items()}
        if unseen:
            pieces = {key: part[part.protocol.eq(unseen) if key == 'test' else part.protocol.ne(unseen)]
                      for key, part in pieces.items()}
        if group_limit:
            pieces['train'] = pieces['train'][pieces['train'].seed.isin(splits['train'][:group_limit])]
        train, cal, valid, test = (pieces[k] for k in ('train','calibration','validation','test'))
        if any(part.empty for part in pieces.values()) or train[label].nunique() < 2:
            rows.append(dict(experiment=name, target=target, horizon=horizon, status='insufficient class support'))
            return None
        # Deterministic uniform thinning for tuning runtime; refit on all
        # training rows after choosing hyperparameters in grouped CV.
        tuning = train.groupby('seed', group_keys=False).sample(
            n=min(900, int(train.groupby('seed').size().min())), random_state=22)
        options = candidates if tune_all else {'Gradient boosting':candidates['Gradient boosting']}
        best = None
        for candidate, (model, params) in options.items():
            search = RandomizedSearchCV(pipeline(feature_set, clone(model)),
                                        {f'model__{k}':v for k,v in params.items()},
                                        n_iter=3 if tune_all else 2, scoring='average_precision',
                                        cv=GroupKFold(n_splits=min(3, tuning.seed.nunique())),
                                        random_state=94, error_score='raise', refit=False)
            with warnings.catch_warnings():
                warnings.filterwarnings('ignore', message='No positive class found')
                search.fit(tuning[feature_set], tuning[label], groups=tuning.seed)
            estimator = pipeline(feature_set, clone(model)).set_params(**search.best_params_)
            estimator.fit(train[feature_set], train[label])
            calibrator = None
            if cal[label].nunique() == 2:
                calibrator = LogisticRegression(C=100).fit(logit(probabilities(estimator, cal, feature_set)), cal[label])
            pv = calibrate(calibrator, probabilities(estimator, valid, feature_set))
            threshold = max(np.linspace(.02,.98,49), key=lambda t: f1_score(valid[label], pv >= t, zero_division=0))
            p = calibrate(calibrator, probabilities(estimator, test, feature_set))
            result = score(test[label], p, threshold)
            rows.append(dict(experiment=name, target=target, horizon=horizon, model=candidate, status='evaluated',
                             cv_pr_auc=search.best_score_, threshold=threshold, **result))
            trial = (search.best_score_, candidate, estimator, calibrator, threshold, test, p, result)
            if best is None or trial[0] > best[0]:
                best = trial
        _, candidate, estimator, calibrator, threshold, test, p, result = best
        rows[-len(options) + list(options).index(candidate)]['selected'] = True
        print(f'ML {name} {target} {horizon}s: {candidate}, AP={result["pr_auc"]:.3f}', flush=True)
        if save:
            joblib.dump(dict(model=estimator, calibrator=calibrator, threshold=threshold,
                             features=feature_set), artifacts/f'{name}_{target}_{horizon}.joblib', compress=3)
            pred = test[['run','seed','protocol','time',label,f'{target}_lead']].copy()
            pred.columns = ['run','seed','protocol','time','actual','lead_s']
            pred['probability'], pred['threshold'], pred['experiment'] = p, threshold, name
            predictions.append(pred)
            for protocol, part in pred.groupby('protocol'):
                if name == 'unified' and target == 'instability' and horizon == 6:
                    rows.append(dict(experiment=f'unified_on_{protocol}', target=target, horizon=horizon,
                                     model=candidate, status='evaluated', selected=True,
                                     **score(part.actual.to_numpy(), part.probability.to_numpy(), threshold)))
            hits = pred[(pred.actual == 1) & (pred.probability >= threshold)]
            # One earliest alarm per observed event/run. Round only to join
            # float-valued simulation timestamps across observation rows.
            hits = hits.assign(event=(hits.time + hits.lead_s).round(7))
            for (run, event), group in hits.groupby(['run','event']):
                leads.append(dict(experiment=name, run=run, event=event, lead_s=group.lead_s.max()))
        if name == 'unified' and target == 'instability' and horizon == 6:
            rng = np.random.default_rng(28)
            shuffled = test[feature_set].copy()
            for feature in feature_set:
                repeats = []
                values = shuffled[feature].to_numpy(copy=True)
                for _ in range(3):
                    shuffled[feature] = rng.permutation(values)
                    perturbed = calibrate(calibrator, probabilities(estimator, shuffled, feature_set))
                    repeats.append(result['pr_auc']-average_precision_score(test[label], perturbed))
                shuffled[feature] = values
                importance.append(dict(feature=feature, ap_drop=np.mean(repeats), sd=np.std(repeats)))
        return result

    execute('unified', tune_all=True, save=True)
    protocols = sorted(frame.protocol.unique())
    for name in protocols:
        execute(f'specialist_{name}', selected=[name], tune_all=True, save=True)
        execute(f'leave_out_{name}', unseen=name, save=True)
    for horizon in (3, 12):
        execute('horizon', horizon=horizon)
    for target in ('delay','fork','reorg','stall'):
        selected = ('pbft','tendermint') if target == 'stall' else (
            ('nakamoto','pow','pos') if target in ('fork','reorg') else None)
        execute('target', target=target, selected=selected)
    execute('ablation_no_identity', feature_set=[m for m in base_features if m != 'protocol'])
    execute('ablation_state_only', feature_set=list(STATE)+['protocol'])
    execute('ablation_no_gap', feature_set=[m for m in base_features if m != 'gap'])
    for n in (max(3,len(splits['train'])//4), max(4,len(splits['train'])//2), len(splits['train'])):
        result = execute(f'learning_{n}', group_limit=n)
        if result:
            learning.append(dict(training_seeds=n, **result))
    destination = root/'ml_comparison'
    pd.DataFrame(rows).to_csv(destination/'scores.csv', index=False)
    pd.concat(predictions, ignore_index=True).to_csv(destination/'predictions.csv.gz', index=False)
    pd.DataFrame(importance).to_csv(destination/'permutation_importance.csv', index=False)
    pd.DataFrame(leads).to_csv(destination/'lead_time.csv', index=False)
    pd.DataFrame(learning).to_csv(destination/'learning_curve.csv', index=False)
