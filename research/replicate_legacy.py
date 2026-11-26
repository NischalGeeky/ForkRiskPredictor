"""Verify the original production-baseline event-log hashes with the Go CLI."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from pathlib import Path
import re
import shutil
from subprocess import run
from tempfile import TemporaryDirectory


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--go', default='go')
    cli.add_argument('--workers', type=int, default=4)
    cli.add_argument('--out', type=Path, default=Path('results/raw_data/legacy_replication.csv'))
    args = cli.parse_args()
    with open('verification/run_summary.csv', newline='', encoding='utf-8') as file:
        archived = {int(row['seed']): row for row in csv.DictReader(file) if row['scenario'] == 'baseline'}
    with TemporaryDirectory(prefix='forkrisk_legacy_') as folder:
        root = Path(folder)
        binary = root / 'metrics.exe'
        run([args.go,'build','-buildvcs=false','-o',str(binary),'./cmd/metrics'],check=True)
        config = Path('scenarios/production/baseline.yaml').read_text(encoding='utf-8')
        config = re.sub(r'^output_dir:.*$', f'output_dir: "{(root/"logs").as_posix()}"', config, flags=re.M)
        scenario = root/'baseline.yaml'
        scenario.write_text(config,encoding='utf-8')

        def verify(seed):
            csv_path = root/f'metrics_{seed}.csv'
            result = run([str(binary),'--scenario',str(scenario),'--seed',str(seed),'--csv',str(csv_path)],
                         text=True,capture_output=True,check=True)
            event_hash = re.search(r'Log SHA-256: ([0-9a-f]{64})', result.stdout)[1]
            with csv_path.open(newline='',encoding='utf-8') as stream:
                current = next(csv.DictReader(stream))
            expected = archived[seed]['log_sha256']
            shutil.rmtree(root/'logs'/current['run_id'])
            print(f'Seed {seed:02} matched: {event_hash == expected}',flush=True)
            return dict(**current, event_sha256=event_hash, archived_sha256=expected, exact_match=event_hash==expected)

        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            rows = list(pool.map(verify,sorted(archived)))
    args.out.parent.mkdir(parents=True,exist_ok=True)
    with args.out.open('w',newline='',encoding='utf-8') as file:
        writer = csv.DictWriter(file,fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    if not all(row['exact_match'] for row in rows):
        raise SystemExit('At least one archived event hash differs')


if __name__ == '__main__':
    main()
