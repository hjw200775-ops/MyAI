"""Run every offline entry in its own synthetic DB/settings sandbox."""
import os
from pathlib import Path
import re
import subprocess
import sys


def main():
    root = Path(__file__).resolve().parents[1]
    failed, count = [], 0
    for target in sorted((root/'tests').glob('*_test.py')):
        result = subprocess.run(
            [sys.executable, str(root/'tests'/'run_offline.py'), str(target)],
            cwd=root, env={**os.environ, 'PYTHONIOENCODING':'utf-8'},
            capture_output=True, text=True, encoding='utf-8', errors='replace')
        output = result.stdout+result.stderr
        count += sum(int(value) for value in re.findall(r'Ran (\d+) tests?', output))
        print(f'{target.name}: '+('PASS' if result.returncode == 0 else 'FAIL'), flush=True)
        if result.returncode:
            failed.append(target.name)
            print(output, flush=True)
    print(f'Unittest cases: {count}; failed entries: {len(failed)}', flush=True)
    return bool(failed)


if __name__ == '__main__':
    sys.exit(main())
