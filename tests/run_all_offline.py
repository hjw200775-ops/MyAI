"""Bounded, serial offline regression with persistent per-entry evidence."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time


def run_entry(root, target, logs, timeout):
    start = time.perf_counter()
    log = logs / (target.name + '.log')
    # Each entry has a finite, configurable budget. Large synthetic heartbeat
    # suites take about a minute on Windows; the old external 40s cap truncated
    # successful suites. This changes no test assertions or production timing.
    with log.open('w', encoding='utf-8') as output:
        try:
            result = subprocess.run([sys.executable, str(root/'tests/run_offline.py'), str(target)],
                cwd=root, env={**os.environ, 'PYTHONIOENCODING':'utf-8',
                'PYTHONDONTWRITEBYTECODE':'1', 'MYAI_LOAD_DOTENV':'0',
                'MYAI_TEST_TEMP_ROOT':str(logs/'synthetic'),
                'MYAI_TEST_TRACE_TIMEOUT':str(max(.1, timeout*.8))},
                stdout=output, stderr=subprocess.STDOUT, timeout=timeout)
            status = 'PASS' if result.returncode == 0 else 'FAIL'
            returncode = result.returncode
        except subprocess.TimeoutExpired:
            status, returncode = 'TIMEOUT', None
    text = log.read_text(encoding='utf-8', errors='replace')
    cases = re.findall(r'^Ran (\d+) tests?', text, re.M)
    audits = re.findall(r'^OFFLINE_AUDIT (.+)$', text, re.M)
    return {'entry':target.name, 'status':status, 'returncode':returncode,
            'elapsed_seconds':round(time.perf_counter()-start, 3),
            'reported_unittest_cases':int(cases[-1]) if cases else 0,
            'audit':json.loads(audits[-1]) if audits else None, 'log':log.name}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('targets', nargs='*')
    parser.add_argument('--timeout', type=float, default=180)
    parser.add_argument('--logs-dir', type=Path)
    args = parser.parse_args(argv)
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error('--timeout must be positive')
    root = Path(__file__).resolve().parents[1]
    targets = [Path(t).resolve() for t in args.targets] if args.targets else sorted((root/'tests').glob('*_test.py'))
    if any(t.parent != root/'tests' or not t.name.endswith('_test.py') or not t.is_file() for t in targets):
        parser.error('targets must be project tests/*_test.py entries')
    logs = (args.logs_dir or root/'work/offline-results').resolve()
    logs.mkdir(parents=True, exist_ok=True)
    results = []
    for target in targets:
        print('RUN ' + target.name, flush=True)
        result = run_entry(root, target, logs, args.timeout)
        results.append(result)
        summary = {'entries':len(results), 'passed':sum(r['status']=='PASS' for r in results),
            'failed':sum(r['status']=='FAIL' for r in results),
            'timeouts':sum(r['status']=='TIMEOUT' for r in results),
            'reported_unittest_cases':sum(r['reported_unittest_cases'] for r in results),
            'timeout_seconds':args.timeout, 'results':results}
        (logs/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f"{target.name}: {result['status']} ({result['elapsed_seconds']:.3f}s)", flush=True)
    print(f"Entries: {len(results)}; PASS: {summary['passed']}; FAIL: {summary['failed']}; TIMEOUT: {summary['timeouts']}; reported unittest cases: {summary['reported_unittest_cases']}", flush=True)
    return int(bool(summary['failed'] or summary['timeouts']))


if __name__ == '__main__':
    sys.exit(main())
