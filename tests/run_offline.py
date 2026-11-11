"""Run one test entry with isolated state and an audited network/DB boundary."""
import argparse
import faulthandler
import json
import os
from pathlib import Path
import runpy
import socket
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target')
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    target = Path(args.target).resolve()
    if target.parent != root / 'tests' or not target.name.endswith('_test.py'):
        parser.error('target must be a project tests/*_test.py entry')
    # Use a task-owned base rather than platform sandbox temp paths. Nested
    # tempfile fixtures and crash-test children inherit the same synthetic base.
    base = Path(os.environ.get('MYAI_TEST_TEMP_ROOT', root / 'work' / 'offline-temp')).resolve()
    base.mkdir(parents=True, exist_ok=True)
    os.environ['TMP'] = os.environ['TEMP'] = str(base)
    tempfile.tempdir = str(base)
    from offline_guard import install_audit_guard
    counts = install_audit_guard(base)

    def forbidden(*args, **kwargs):
        counts['network_blocked'] += 1
        raise AssertionError('Network disabled during offline tests')

    socket.socket.connect = forbidden
    socket.socket.connect_ex = forbidden
    socket.create_connection = forbidden
    os.environ['MYAI_LOAD_DOTENV'] = '0'
    # Never inherit evidence export paths from a previous live-model session.
    os.environ.pop('MYAI_CLOSEOUT_EVIDENCE', None)
    with tempfile.TemporaryDirectory(dir=base) as folder:
        for key, name in [('MYAI_DB_PATH','memory.db'), ('MYAI_DATA_DIR','data'),
                          ('MYAI_SETTINGS_PATH','settings.json'), ('MYAI_UI_PREFS_PATH','ui_prefs.json')]:
            os.environ[key] = str(Path(folder) / name)
        trace_after = float(os.environ.get('MYAI_TEST_TRACE_TIMEOUT', '120'))
        if trace_after > 0:
            faulthandler.dump_traceback_later(trace_after)
        sys.argv = [str(target)]
        try:
            runpy.run_path(str(target), run_name='__main__')
        finally:
            faulthandler.cancel_dump_traceback_later()
            print('OFFLINE_AUDIT ' + json.dumps(counts, sort_keys=True), flush=True)


if __name__ == '__main__':
    main()
