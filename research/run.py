"""Windows-compatible experiment entry point, with atomic per-run checkpoints."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
import gzip
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import platform
import sys

from .design import CHAINS, PROTOCOLS, cases
from .protocols import protocol_factory
from .simulator import Simulation


def source_digest():
    root = Path(__file__).parent
    files = ('design.py', 'simulator.py', 'protocols.py')
    return hashlib.sha256(b''.join((root/f).read_bytes() for f in files)).hexdigest()


def run_job(job):
    case, protocol, seed, root, digest = job
    folder = root / 'raw_data' / 'runs'
    path = folder / f'{case.name}_{case.level}_{protocol}_{seed:03}.json.gz'
    header = dict(case=asdict(case), protocol=protocol, seed=seed, source=digest)
    if path.exists():
        try:
            with gzip.open(path, 'rt', encoding='utf-8') as file:
                if json.load(file)['design'] == header:
                    return path
        except (OSError, KeyError, ValueError, EOFError):
            pass
    output = Simulation(case, seed, protocol).run(protocol_factory(protocol))
    assert output['metrics']['goodput'] * case.duration <= output['timeline'][-1]['offered'] + 1e-6
    temp = path.with_suffix('.tmp')
    with gzip.open(temp, 'wt', encoding='utf-8') as file:
        json.dump(dict(design=header, **output), file, allow_nan=False, separators=(',', ':'))
    temp.replace(path)
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['quick', 'standard', 'full'], default='standard')
    parser.add_argument('--workers', default=4, type=int)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--simulate-only', action='store_true')
    args = parser.parse_args()
    seeds, duration = {'quick': (3, 50), 'standard': (30, 100), 'full': (50, 150)}[args.mode]
    root = args.out or Path('results' if args.mode != 'quick' else 'quick_results')
    (root/'raw_data/runs').mkdir(parents=True, exist_ok=True)
    (root/'logs').mkdir(exist_ok=True)
    digest = source_digest()
    jobs = [(case, protocol, seed, root, digest) for case in cases(duration)
            for protocol in PROTOCOLS
            if case.name != 'concentration' or protocol in CHAINS[1:]
            for seed in range(1, seeds+1)]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        paths = []
        for i, path in enumerate(pool.map(run_job, jobs, chunksize=4), 1):
            paths.append(str(path.relative_to(root)))
            if i % 100 == 0 or i == len(jobs):
                print(f'{i}/{len(jobs)} simulation runs', flush=True)
    versions = {name:version(name) for name in ('numpy','pandas','scipy','scikit-learn','matplotlib','joblib')}
    manifest = dict(mode=args.mode, seed_count=seeds, duration_s=duration, runs=len(jobs),
                    protocols=PROTOCOLS, cases=[asdict(case) for case in cases(duration)],
                    python=sys.version, platform=platform.platform(), dependencies=versions, simulator_sha256=digest,
                    checkpoints=paths)
    (root/'experiment_manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    if not args.simulate_only:
        from .analysis import analyze
        analyze(root)


if __name__ == '__main__':
    main()
