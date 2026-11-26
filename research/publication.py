"""Run-level statistical inference and exportable publication figures."""
from itertools import combinations
import gzip
import json
from pathlib import Path
import shutil
import warnings

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import friedmanchisquare, wilcoxon
from sklearn.calibration import calibration_curve
from sklearn.metrics import precision_recall_curve, roc_curve

from .design import PROTOCOLS
from .diagnostics import diagnostics, grouped_shapley

LABEL = dict(zip(PROTOCOLS, ('Nakamoto', 'PoW', 'PoS', 'PBFT', 'Tendermint')))
COLORS = dict(zip(PROTOCOLS, ('#0072B2','#D55E00','#009E73','#8E589D','#9B6500')))
MARKERS = dict(zip(PROTOCOLS, ('o','s','^','D','v')))
STYLES = ('-', '--', '-.', ':', (0,(5,1,1,1)))
NAMES = {
    'tps':'Included transactions per second', 'goodput':'Finalized transactions per second',
    'finality_mean':'Mean finality latency (s)', 'finality_median':'Median finality latency (s)',
    'finality_p95':'95th-percentile finality latency (s)', 'inclusion_mean':'Inclusion delay (s)',
    'completion':'Finalized fraction of offered transactions', 'messages_per_tx':'Messages per finalized transaction',
    'bytes_per_second':'Transmitted bytes per second', 'fork_rate':'Sibling proposals per proposal',
    'stale_rate':'Observer noncanonical fraction', 'reorg_count':'Local reorganization count',
    'disagreement':'Fraction outside modal node view', 'stall_count':'Observer round timeouts',
    'no_finality':'Fraction of runs with zero finalized transactions',
    'instability_fraction':'Fraction of seconds with starvation', 'recovery':'Post-heal time to finalization (s)',
    'deadline_miss_fraction':'Fraction missing the 12 s deadline', 'block_rate':'Proposed blocks per second',
}

plt.rcParams.update({'font.family':'DejaVu Sans','font.size':8,'axes.spines.top':False,
                     'axes.spines.right':False,'axes.labelsize':8,'legend.fontsize':7,
                     'pdf.fonttype':42, 'svg.fonttype':'none','savefig.facecolor':'white',
                     'axes.grid':True, 'grid.alpha':.19, 'axes.axisbelow':True})


def interval(values, key=34):
    x = np.asarray(values, dtype=float)
    x = x[np.isfinite(x)]
    if len(x) == 0:
        return (np.nan, np.nan)
    rng = np.random.default_rng(key)
    means = rng.choice(x, size=(1800, len(x)), replace=True).mean(axis=1)
    return tuple(np.percentile(means, [2.5,97.5]))


def stats(root, runs):
    keys = ['scenario','level','protocol']
    measures = [c for c in runs if c not in keys + ['seed','run']]
    summaries, tests, omnibus = [], [], []
    for (scenario, level), group in runs.groupby(keys[:2], sort=False):
        for metric in measures:
            if metric == 'recovery_censored':
                continue
            matrix = group.pivot(index='seed', columns='protocol', values=metric)
            for protocol in matrix:
                y = matrix[protocol].dropna().astype(float)
                if y.empty:
                    continue
                lo, hi = interval(y)
                summaries.append(dict(scenario=scenario, level=level, protocol=protocol, metric=metric,
                                      n=len(y), mean=y.mean(), median=y.median(), sd=y.std(),
                                      q1=y.quantile(.25), q3=y.quantile(.75), low=lo, high=hi))
            if metric not in ('goodput','finality_p95','messages_per_tx','instability_fraction'):
                continue
            clean = matrix.dropna(axis=1, how='all').dropna()
            if clean.shape[1] >= 3 and len(clean) >= 5:
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore', RuntimeWarning)
                    result = friedmanchisquare(*(clean[p] for p in clean))
                omnibus.append(dict(scenario=scenario,level=level,metric=metric,n=len(clean),
                                    statistic=result.statistic,p=result.pvalue))
            for a,b in combinations(matrix.columns,2):
                v = matrix[[a,b]].dropna()
                if len(v) < 5:
                    continue
                diff = v[a]-v[b]
                nonzero = diff[diff.ne(0)]
                if nonzero.empty:
                    p, effect = 1., 0.
                else:
                    with warnings.catch_warnings():
                        warnings.simplefilter('ignore', RuntimeWarning)
                        p = wilcoxon(diff).pvalue
                    ranks = nonzero.abs().rank()
                    effect = (ranks[nonzero.gt(0)].sum() - ranks[nonzero.lt(0)].sum())/ranks.sum()
                lo, hi = interval(diff)
                tests.append(dict(scenario=scenario,level=level,metric=metric,protocol_a=a,protocol_b=b,
                                  n=len(v),mean_difference=diff.mean(),low=lo,high=hi,
                                  median_difference=diff.median(),rank_biserial=effect,p=p))
    directory = root/'statistical_analysis'
    directory.mkdir(exist_ok=True)
    pair = pd.DataFrame(tests)
    if not pair.empty:
        # Holm family: all pairwise contrasts of a metric across tested conditions.
        for _, subset in pair.groupby('metric'):
            ordered = subset.p.sort_values()
            values = np.minimum(1, np.maximum.accumulate(ordered.to_numpy()*np.arange(len(ordered),0,-1)))
            pair.loc[ordered.index,'p_holm'] = values
    pair.to_csv(directory/'paired_wilcoxon.csv', index=False)
    pd.DataFrame(omnibus).to_csv(directory/'friedman.csv', index=False)
    result = pd.DataFrame(summaries)
    result.to_csv(directory/'run_level_summary.csv', index=False)
    return result, pair


class Figures:
    def __init__(self, root):
        self.root = root
        self.index = []

    def save(self, fig, category, title, data, caption, configuration, curated=False):
        ident = f'fig{len(self.index)+1:02d}_{title}'
        path = self.root/category
        path.mkdir(parents=True, exist_ok=True)
        data.to_csv(path/f'{ident}.csv', index=False)
        for ext in ('png','pdf','svg'):
            fig.savefig(path/f'{ident}.{ext}', dpi=600, bbox_inches='tight', pad_inches=.08)
            if curated:
                shutil.copy2(path/f'{ident}.{ext}', self.root/'report_ready')
        if curated:
            shutil.copy2(path/f'{ident}.csv', self.root/'report_ready')
        plt.close(fig)
        self.index.append(dict(figure=len(self.index)+1, file=str(Path(category)/ident),
                               caption=caption, configuration=configuration, report_ready=curated))

    def bars(self, summary, metric, category, scenario='baseline', level=0, curated=False):
        vals = summary[(summary.metric == metric)&(summary.scenario == scenario)&(summary.level==level)]
        vals = vals.set_index('protocol').reindex(PROTOCOLS).dropna(subset=['mean']).reset_index()
        if vals.empty:
            return
        fig, ax = plt.subplots(figsize=(3.6,2.25), layout='constrained')
        ax.bar([LABEL[p] for p in vals.protocol], vals['mean'], color=[COLORS[p] for p in vals.protocol],
               yerr=np.maximum(0,[vals['mean']-vals.low, vals.high-vals['mean']]), capsize=3)
        ax.set_ylabel(NAMES.get(metric,metric))
        top, bottom = vals.loc[vals['mean'].idxmax()], vals.loc[vals['mean'].idxmin()]
        cap = (f'{LABEL[top.protocol]} had the highest mean ({top["mean"]:.3g}) and '
               f'{LABEL[bottom.protocol]} the lowest ({bottom["mean"]:.3g}). '
               'Bars show run means with seed-bootstrap 95% intervals.')
        self.save(fig,category,f'{scenario}_{metric}',vals,cap,f'{scenario}, level {level}',curated)

    def lines(self, summary, metric, scenario, category, curated=False):
        vals = summary[(summary.metric==metric)&summary.scenario.isin([scenario,'baseline'])]
        if not (vals.scenario==scenario).any():
            return
        fig, ax = plt.subplots(figsize=(3.6,2.35),layout='constrained')
        for i, protocol in enumerate(PROTOCOLS):
            part = vals[vals.protocol==protocol].sort_values('level')
            if not (part.scenario==scenario).any():
                continue
            ax.errorbar(part.level,part['mean'],yerr=np.maximum(0,[part['mean']-part.low,part.high-part['mean']]),
                        label=LABEL[protocol],color=COLORS[protocol],marker=MARKERS[protocol],
                        ls=STYLES[i], linewidth=1.15,capsize=2)
        ax.set(xticks=[0,1,2], xticklabels=['Baseline','Level 1','Level 2'],ylabel=NAMES.get(metric,metric))
        ax.legend(ncol=2,frameon=False)
        high = vals[vals.level==2].sort_values('mean',ascending=False)
        if high.empty:
            obs = 'No run contributed an observation at level 2.'
        else:
            row = high.iloc[0]
            obs = f'At level 2, the largest mean was {row["mean"]:.3g} for {LABEL[row.protocol]}.'
        self.save(fig,category,f'{scenario}_{metric}',vals,obs+' Error bars are run-bootstrap 95% intervals.',
                  f'Paired baseline and {scenario} levels; parameters in the manifest.',curated)

    def heat(self, table, data, category, title, unit, caption, configuration, curated=False):
        fig, ax = plt.subplots(figsize=(5.1,max(2.5,min(7,.27*len(table)+1.2))),layout='constrained')
        image = ax.imshow(table, cmap='cividis', aspect='auto', interpolation='none')
        ax.set_xticks(range(len(table.columns)),table.columns,rotation=28,ha='right')
        ax.set_yticks(range(len(table.index)),table.index)
        fig.colorbar(image,ax=ax,label=unit,shrink=.86)
        self.save(fig,category,title,data,caption,configuration,curated)


def ml_figures(figures):
    root = figures.root/'ml_comparison'
    scores_path = root/'scores.csv'
    if not scores_path.exists():
        return []
    score = pd.read_csv(scores_path)
    prediction = pd.read_csv(root/'predictions.csv.gz')
    category = 'ml_comparison/'
    main = score[score.experiment.eq('unified') & score.target.eq('instability')].sort_values('pr_auc')
    selected = main[main.selected.eq(True)].iloc[0]
    boost = main[main.model.eq('Gradient boosting')]
    horizon_rows = pd.concat([score[score.selected.eq(True)&score.experiment.eq('horizon')], boost])
    ablation_rows = pd.concat([score[score.selected.eq(True)&score.experiment.str.startswith('ablation_')],
                               boost.assign(experiment='full_features')])
    for name, vals, dest, axis in (
        ('model_performance',main,'model_performance','model'),
        ('specialist_vs_unified',score[score.selected.eq(True)&score.experiment.str.match('specialist_|unified_on_')],
         'protocol_specific','experiment'),
        ('prediction_horizons',horizon_rows,
         'prediction_horizons','horizon'),
        ('feature_ablation',ablation_rows,
         'ablation_studies','experiment'),
        ('learning_curve',pd.read_csv(root/'learning_curve.csv'),'model_performance','training_seeds')):
        if vals.empty:
            continue
        fig, ax = plt.subplots(figsize=(5,2.55),layout='constrained')
        ax.barh(vals[axis].astype(str).str.replace('_',' '),vals.pr_auc,color='#0072B2')
        ax.set_xlabel('Average precision (PR-AUC)')
        ax.set_xlim(0,1)
        peak = vals.loc[vals.pr_auc.idxmax()]
        figures.save(fig,category+dest,name,vals,
                     f'The largest observed held-out average precision in this panel was {peak.pr_auc:.3f} ({peak[axis]}).',
                     'Untouched seed groups; all choices made from disjoint training and validation groups.',
                     name in ('model_performance','specialist_vs_unified'))
    unseen = score[score.experiment.str.startswith('leave_out_')].copy()
    unseen['held_out'] = unseen.experiment.str.replace('leave_out_','',regex=False).map(LABEL)
    figures.heat(unseen.set_index('held_out')[['pr_auc','f1','recall','brier']],unseen,
                 category+'cross_consensus','cross_consensus','Metric value',
                 f'Leave-one-protocol-out average precision ranged from {unseen.pr_auc.min():.3f} '
                 f'to {unseen.pr_auc.max():.3f}; Brier scores measure probability error.',
                 'Each row holds out a protocol and independent seeds.',True)
    pred = prediction[prediction.experiment.eq('unified')]
    fig, axes = plt.subplots(1,3,figsize=(7.1,2.4),layout='constrained')
    curves = []
    for protocol,g in pred.groupby('protocol'):
        if g.actual.nunique()<2:
            continue
        roc_x,roc_y,_ = roc_curve(g.actual,g.probability)
        pr_y,pr_x,_ = precision_recall_curve(g.actual,g.probability)
        cal_y,cal_x = calibration_curve(g.actual,g.probability,n_bins=8,strategy='quantile')
        for ax,x,y,kind in zip(axes,(roc_x,pr_x,cal_x),(roc_y,pr_y,cal_y),('ROC','PR','Calibration')):
            ax.plot(x,y,color=COLORS[protocol],label=LABEL[protocol],linewidth=1.2)
            curves.extend(dict(protocol=protocol,curve=kind,x=a,y=b) for a,b in zip(x,y))
    for ax,x,y in zip(axes,('False-positive rate','Recall','Mean forecast probability'),
                      ('True-positive rate','Precision','Observed frequency')):
        ax.set(xlabel=x,ylabel=y,xlim=(0,1),ylim=(0,1))
    axes[0].plot([0,1],[0,1],'k:',alpha=.5)
    axes[2].plot([0,1],[0,1],'k:',alpha=.5)
    axes[1].legend(frameon=False)
    figures.save(fig,category+'unified_model','discrimination_and_calibration',pd.DataFrame(curves),
                 f'The selected unified model achieved pooled average precision {selected.pr_auc:.3f} '
                 f'against prevalence {selected.prevalence:.3f}, with Brier score {selected.brier:.3f}.',
                 'Six-second starvation onset forecasting, held-out seeds.',True)
    matrix = np.array([[selected.tn,selected.fp],[selected.fn,selected.tp]])
    fig, ax = plt.subplots(figsize=(3.2,2.6),layout='constrained')
    ax.imshow(matrix,cmap='Blues')
    for (i,j),v in np.ndenumerate(matrix):
        ax.text(j,i,str(int(v)),ha='center',va='center',color='white' if v > matrix.max()/2 else 'black')
    ax.set(xticks=[0,1],yticks=[0,1],xlabel='Forecast',ylabel='Observed')
    figures.save(fig,category+'unified_model','confusion_matrix',pd.DataFrame(matrix),
                 f'The validation-selected cutoff gave recall {selected.recall:.3f} and false alarm rate '
                 f'{selected.false_alarm:.3f}.','Six-second held-out forecasts.')
    imp = pd.read_csv(root/'permutation_importance.csv').nlargest(12,'ap_drop').sort_values('ap_drop')
    fig,ax = plt.subplots(figsize=(4.7,2.8),layout='constrained')
    ax.barh(imp.feature,imp.ap_drop,xerr=imp.sd,color='#009E73')
    ax.set_xlabel('Average precision decrease after permutation')
    figures.save(fig,category+'explainability','permutation_importance',imp,
                 f'Permuting {imp.iloc[-1].feature} yielded the largest observed score drop. '
                 'Correlated predictors can redistribute importance.','Unified six-second model; three permutations.',True)
    alarms_path = root/'lead_time.csv'
    if alarms_path.stat().st_size > 1:
        alarms = pd.read_csv(alarms_path)
        part = alarms[alarms.experiment.eq('unified')]
        if not part.empty:
            fig,ax = plt.subplots(figsize=(3.6,2.2),layout='constrained')
            ax.hist(part.lead_s,bins=np.arange(0,8),color='#0072B2',edgecolor='white')
            ax.set(xlabel='Earliest true alarm lead time (s)',ylabel='Detected episodes')
            figures.save(fig,category+'unified_model','early_warning',part,
                         f'The earliest true alarm for each detected episode had median lead {part.lead_s.median():.1f} s.',
                         'Held-out episodes with at least one correct warning.',True)
    example = pred[pred.actual.eq(1)].groupby('run').size().sort_values(ascending=False)
    if len(example):
        trace = pred[pred.run.eq(example.index[0])].sort_values('time')
        fig,ax = plt.subplots(figsize=(4.7,2.3),layout='constrained')
        ax.plot(trace.time,trace.probability,color='#0072B2',label='Forecast')
        ax.step(trace.time,trace.actual,where='post',color='#D55E00',alpha=.7,label='Observed target')
        ax.plot(trace.time,trace.threshold,':k',label='Cutoff')
        ax.set(xlabel='Simulation time (s)',ylabel='Probability / observed label',ylim=(-.03,1.04))
        ax.legend(frameon=False)
        figures.save(fig,category+'unified_model','forecast_timeline',trace,
                     "Illustrative held-out run selected by the largest positive-label count. "
                     "Gaps occur when a new onset cannot be forecast.",
                     str(example.index[0]))
    diagnostics(figures.root, prediction)
    shap, groups = grouped_shapley(figures.root)
    ranked = shap[groups].abs().mean().sort_values()
    fig,ax=plt.subplots(figsize=(4.8,2.5),layout='constrained')
    ax.barh(ranked.index,ranked,color='#8E589D')
    ax.set_xlabel('Mean absolute Shapley contribution to forecast probability')
    figures.save(fig,category+'explainability','grouped_shapley',shap,
                 f'{ranked.index[-1]} contributed the largest mean absolute probability change '
                 f'({ranked.iloc[-1]:.3f}). Values combine correlated variables within each declared family.',
                 'Exact four-family interventional Shapley calculation with 20 training background rows '
                 'and 240 held-out windows.',True)
    return [selected, unseen]




def recovery_figure(figures, manifest):
    traces = []
    for name in manifest['checkpoints']:
        if not Path(name).name.startswith('recovery_2_'):
            continue
        with gzip.open(figures.root/name,'rt',encoding='utf-8') as file:
            result = json.load(file)
        heal = result['design']['case']['duration']*.66
        timeline = pd.DataFrame(result['timeline'])
        timeline['goodput'] = timeline.finalized.diff(5)/5
        trace = timeline.assign(protocol=result['design']['protocol'],time=timeline.time-heal)
        traces.append(trace[['protocol','time','goodput']])
    if not traces:
        return
    stats = pd.concat(traces).groupby(['protocol','time']).goodput.agg(['median','count']).reset_index()
    fig,ax = plt.subplots(figsize=(5.1,2.55),layout='constrained')
    for p,g in stats.groupby('protocol'):
        ax.plot(g.time,g['median'],label=LABEL[p],color=COLORS[p])
    ax.axvline(0,color='black',linestyle=':',label='Partition heals')
    ax.set(xlabel='Time relative to healing (s)',ylabel='Median 5 s finalized TPS')
    ax.legend(ncol=2,frameon=False)
    during = stats[(stats.time < -.01)&(stats.time >= -8)].groupby('protocol')['median'].mean()
    after = stats[(stats.time >= 2)&(stats.time <= 13)].groupby('protocol')['median'].mean()
    state = ', '.join(f'{LABEL[p]} {during[p]:.1f} to {after[p]:.1f}' for p in during.index)
    figures.save(fig,'consensus_comparison/recovery','recovery_timeline',stats,
                 f'Mean of median trace values before and after healing (tx/s): {state}.',
                 'Heavy partition plus time-varying latency. Five-second backward rolling throughput.',True)


def seed_distribution(figures, runs):
    data = runs[runs.scenario.isin(['baseline','combined'])].copy()
    data['condition'] = data.scenario + ' ' + data.level.astype(str)
    fig, axes = plt.subplots(1,3,sharey=True,figsize=(7.1,2.6),layout='constrained')
    rng = np.random.default_rng(770)
    for ax,(condition,g) in zip(axes,data.groupby('condition',sort=False)):
        for i,p in enumerate(PROTOCOLS):
            vals = g[g.protocol.eq(p)].goodput
            ax.scatter(i+rng.uniform(-.15,.15,len(vals)),vals,s=9,color=COLORS[p],alpha=.65)
        ax.set(xticks=range(len(PROTOCOLS)),xticklabels=[LABEL[p] for p in PROTOCOLS],title=condition.title())
        ax.tick_params(axis='x',labelrotation=35)
    axes[0].set_ylabel(NAMES['goodput'])
    figures.save(fig,'statistical_analysis','seed_distributions',data,
                 'Individual seeds expose the outcome dispersion that a mean alone hides.',
                 'Baseline and two combined-stress severities.',True)


def publish(root, runs, delays, depths, manifest):
    for folder in ('report_ready','tables','summary'):
        (root/folder).mkdir(exist_ok=True)
    summary, pairs = stats(root,runs)
    figures = Figures(root)
    top = 'consensus_comparison/'
    for metric in ('tps','goodput','finality_mean','finality_p95','inclusion_mean','messages_per_tx',
                   'bytes_per_second','block_rate'):
        figures.bars(summary,metric,top+'performance',curated=metric in ('goodput','messages_per_tx'))
    for metric in ('fork_rate','stale_rate','reorg_count','stall_count','disagreement','no_finality'):
        figures.bars(summary,metric,top+'stability',curated=metric in ('fork_rate','stall_count'))
    for scenario, metrics, directory in (
        ('load',('tps','goodput'),'performance'), ('latency',('tps','goodput','finality_p95'),'network_stress'),
        ('propagation',('goodput',),'network_stress'), ('proposal_rate',('fork_rate','stall_count'),'stability'),
        ('size',('tps','finality_p95','bytes_per_second'),'scalability'),
        ('loss',('goodput','stall_count'),'network_stress'), ('churn',('completion','goodput'),'network_stress'),
        ('congestion',('goodput','finality_p95'),'network_stress'), ('dynamic',('goodput',),'network_stress'),
        ('byzantine',('goodput','no_finality'),'fault_tolerance'),
        ('combined',('goodput','instability_fraction','deadline_miss_fraction'),'network_stress'),
        ('concentration',('goodput','fork_rate'),'fault_tolerance'),
        ('partition',('recovery','goodput'),'recovery'), ('recovery',('recovery','goodput'),'recovery')):
        for metric in metrics:
            figures.lines(summary,metric,scenario,top+directory,
                          curated=(scenario,metric) in {('size','bytes_per_second'),('combined','goodput'),
                                                        ('byzantine','goodput'),('partition','recovery')})
    for frame,value,category,title,xlabel in (
        (delays[delays.scenario.eq('baseline')] if not delays.empty else delays,
         'latency_s',top+'performance','finality_ecdf','Transaction latency (s)'),
        (depths[depths.scenario.eq('combined')] if not depths.empty else depths,
         'depth',top+'stability','reorganization_depth','Reorganization depth (blocks)')):
        if frame.empty:
            continue
        fig,ax = plt.subplots(figsize=(3.6,2.4),layout='constrained')
        cooked = []
        for p,g in frame.groupby('protocol'):
            x = np.sort(g[value])
            indices = np.unique(np.linspace(0,len(x)-1,min(400,len(x)),dtype=int))
            gx, gy = x[indices], (indices+1)/len(x)
            ax.step(gx,gy,where='post',color=COLORS[p],label=LABEL[p])
            cooked.extend(dict(protocol=p,x=a,cumulative=b) for a,b in zip(gx,gy))
        ax.set(xlabel=xlabel,ylabel='Empirical cumulative fraction')
        ax.legend(frameon=False)
        med = ', '.join(f'{LABEL[p]} {g[value].median():.2f}' for p,g in frame.groupby('protocol'))
        figures.save(fig,category,title,pd.DataFrame(cooked),
                     f'Observed medians were {med}. The curves are descriptive and pool observed events.',
                     str(frame.scenario.iloc[0]),True)
    base = runs[runs.scenario.eq('baseline')]
    fig,ax=plt.subplots(figsize=(4,2.3),layout='constrained')
    for p,g in base.groupby('protocol'):
        ax.scatter(g.finality_p95,g.goodput,color=COLORS[p],marker=MARKERS[p],label=LABEL[p],s=14,alpha=.7)
    ax.set(xlabel='95th-percentile finality latency (s)',ylabel=NAMES['goodput'])
    ax.legend(frameon=False)
    tradeoff = base.groupby('protocol')[['finality_p95','goodput','messages_per_tx']].mean().dropna()
    tradeoff['pareto_efficient'] = [not any(
        b.goodput>=a.goodput and b.finality_p95<=a.finality_p95 and b.messages_per_tx<=a.messages_per_tx
        and (b.goodput>a.goodput or b.finality_p95<a.finality_p95 or b.messages_per_tx<a.messages_per_tx)
        for _,b in tradeoff.iterrows()) for _,a in tradeoff.iterrows()]
    tradeoff.to_csv(root/'tables'/'baseline_pareto.csv')
    figures.save(fig,top+'performance','throughput_latency_tradeoff',base,'Each point is one seed. The accompanying '
                 'Pareto table includes goodput, p95 latency, and messages per finalized transaction.',
                 'Baseline.',True)
    matrix = runs.groupby(['scenario','level','protocol']).instability_fraction.mean().unstack()
    labeled = matrix.rename(columns=LABEL)
    labeled.index = [f'{s} {l}' for s,l in labeled.index]
    figures.heat(labeled,matrix.reset_index(),top+'stability','starvation_heatmap','Mean starvation fraction',
                 f'The highest observed scenario-level starvation fraction was {matrix.max().max():.3f}.',
                 'All applicable configurations.',True)
    baseline_for_merge = base[['protocol','seed','goodput']].rename(columns={'goodput':'baseline'})
    retained = runs.merge(baseline_for_merge,on=['protocol','seed'])
    retained['retention'] = retained.goodput/retained.baseline.replace(0,np.nan)
    ret = retained.groupby(['scenario','level','protocol']).retention.mean().unstack().rename(columns=LABEL)
    ret.index = [f'{s} {l}' for s,l in ret.index]
    figures.heat(ret,ret.reset_index(),top+'network_stress','performance_retention','Goodput / paired baseline',
                 f'The smallest observed average goodput retention was {ret.min().min():.3f}. '
                 'Values above one can occur when offered load rises.',
                 'Paired seed ratios.',True)
    if not pairs.empty:
        differences = pairs[(pairs.scenario=='baseline')&(pairs.metric=='goodput')]
        if not differences.empty:
            fig,ax = plt.subplots(figsize=(4.7,3.2),layout='constrained')
            diff = differences.mean_difference
            y = np.arange(len(diff))
            ax.errorbar(diff,y,xerr=np.maximum(0,[diff-differences.low,differences.high-diff]),fmt='o',color='#0072B2')
            ax.axvline(0,color='k',lw=.7)
            ax.set(yticks=y,yticklabels=[f'{LABEL[a]} / {LABEL[b]}' for a,b in
                                        zip(differences.protocol_a,differences.protocol_b)],
                   xlabel='Paired goodput difference (tx/s)')
            figures.save(fig,'statistical_analysis','paired_effects',differences,
                         'Intervals resample paired seeds. The data file also gives matched rank-biserial effects '
                         'and Holm-adjusted p-values.','Baseline paired contrasts.',True)
    recovery_figure(figures, manifest)
    seed_distribution(figures, runs)
    if not pairs.empty:
        part = pairs[(pairs.scenario.eq('combined'))&(pairs.level.eq(2))&(pairs.metric.eq('goodput'))]
        if not part.empty:
            effect = pd.DataFrame(np.nan,index=list(LABEL.values()),columns=list(LABEL.values()))
            for _,row in part.iterrows():
                a,b = LABEL[row.protocol_a],LABEL[row.protocol_b]
                effect.loc[a,b],effect.loc[b,a] = row.rank_biserial,-row.rank_biserial
            figures.heat(effect,part,'statistical_analysis','paired_rank_effect_heatmap',
                         'Paired rank-biserial effect',
                         'Positive cells indicate the row protocol tended to have higher goodput than the column protocol.',
                         'Combined stress level 2, paired differences.',True)
    ml = ml_figures(figures)
    pd.DataFrame(figures.index).to_csv(root/'figure_index.csv', index=False)
    (root/'report_ready'/'captions.md').write_text('# Report-ready figure captions\n\n'+'\n\n'.join(
        f'**Figure {row["figure"]:02d}.** {row["caption"]} {row["configuration"]}'
        for row in figures.index if row['report_ready'])+'\n',encoding='utf-8')
    write_summary(root,runs,summary,pairs,manifest,ml,figures.index)
    if ml:
        from .technical_summary import write
        write(root)


def write_summary(root,runs,summary,pairs,manifest,ml,index):
    table = runs.groupby(['scenario','level','protocol']).agg(
        goodput=('goodput','mean'), p95_s=('finality_p95','mean'),
        messages_per_tx=('messages_per_tx','mean'), completion=('completion','mean'),
        starved=('instability_fraction','mean'), recovery_s=('recovery','mean'),
        recovery_censored=('recovery_censored','sum')).reset_index()
    table.to_csv(root/'tables'/'consensus_comparison.csv',index=False)
    shutil.copy2(root/'tables'/'consensus_comparison.csv',root/'report_ready')
    peak = table.copy()
    peak['best_goodput'] = peak.groupby(['scenario','level']).goodput.transform('max')
    peak = peak[np.isclose(peak.goodput,peak.best_goodput)]
    peak.to_csv(root/'tables'/'observed_goodput_leaders.csv',index=False)
    base = table[table.scenario.eq('baseline')]
    lines = ['| Protocol | Goodput (tx/s) | Mean run p95 (s) | Messages/finalized tx |',
             '|---|---:|---:|---:|']
    for _,r in base.iterrows():
        lines.append(f'| {LABEL[r.protocol]} | {r.goodput:.2f} | {r.p95_s:.2f} | {r.messages_per_tx:.2f} |')
    ml_note = 'The quick mode has too few seeds for group-disjoint model fitting.'
    if ml:
        winner, unseen = ml
        ml_note = (f'The unified six-second model selected by grouped CV was **{winner.model}**. '
                   f'On held-out seeds, average precision was {winner.pr_auc:.3f} '
                   f'(prevalence {winner.prevalence:.3f}), F1 {winner.f1:.3f}, recall {winner.recall:.3f}, '
                   f'and Brier score {winner.brier:.3f}. Leave-one-protocol-out AP ranged from '
                   f'{unseen.pr_auc.min():.3f} to {unseen.pr_auc.max():.3f}. Read the attribution and subset '
                   'tables alongside base rates before comparing these scores.')
    text = ('# Experimental summary\n\n'
            f'{manifest["runs"]:,} discrete-event runs used {manifest["seed_count"]} paired seeds per applicable '
            f'configuration. The simulator clock stopped at {manifest["duration_s"]} s.\n\n'
            '## Baseline\n\n'+'\n'.join(lines)+'\n\n'
            '## Risk forecasting\n\n'+ml_note+'\n')
    (root/'summary'/'executive_summary.md').write_text(text,encoding='utf-8')
    (root/'summary'/'consensus_comparison.md').write_text(
        '# Conditional goodput leaders\n\n'+'\n'.join(
            f'- {s}, level {l}: '+', '.join(f'{LABEL[r.protocol]} ({r.goodput:.2f} tx/s)' for _,r in g.iterrows())
            for (s,l),g in peak.groupby(['scenario','level'],sort=False))+
        '\n\nRanks are observed means. See paired effects and adjusted tests for inference.\n',encoding='utf-8')
    worst = table.loc[table.starved.idxmax()]
    violations = runs.groupby('protocol').violations.sum()
    (root/'summary'/'key_findings.md').write_text(
        f'# Key findings\n\n- Worst mean starvation was {worst.starved:.1%} for {LABEL[worst.protocol]} '
        f'in {worst.scenario} level {worst.level}.\n- Recorded confirmation rollbacks or conflicting finality '
        'observations across runs were '+', '.join(f'{LABEL[p]} {int(n)}' for p,n in violations.items())+
        '. Chain rollback counts and BFT safety checks have different meanings.\n\n'+ml_note+'\n',encoding='utf-8')
    (root/'summary'/'limitations.md').write_text(
        '# Interpretation limits\n\nSee [the methodology](../../docs/multiconsensus.md). Latency estimates are '
        'conditional on completion before cutoff. Recovery censored runs are counted in the table. '
        'Bootstrap intervals and tests use seeds, independent transactions are never assumed. '
        'The byte model estimates simulated traffic. Production protocol compatibility and real-network '
        'generalization require external validation.\n',encoding='utf-8')
    (root/'README.md').write_text(
        '# ForkRisk results\n\nStart with [the experimental summary](summary/executive_summary.md). '
        'The manifest lists exact presets and checkpoints. Raw JSON-GZIP files retain metrics, event timestamps, '
        'per-second traces and finality samples. processed_data contains run-level metrics and forecast rows. '
        'Each figure has PNG, PDF, SVG and plotting CSV. The figure index documents the observation and design. '
        'The statistical analysis uses paired seed-level metrics.\n',encoding='utf-8')
