"""Exercise the runner on real synthetic success, failure and timeout entries."""
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from offline_guard import install_audit_guard

spec=importlib.util.spec_from_file_location('offline_suite',Path(__file__).with_name('run_all_offline.py'))
suite=importlib.util.module_from_spec(spec);spec.loader.exec_module(suite)


class OfflineRunner(unittest.TestCase):
    def test_entry_statuses_keep_failures_and_timeouts_distinct_and_preserve_logs(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);tests=root/'tests';tests.mkdir();logs=root/'logs';logs.mkdir()
            (tests/'run_offline.py').write_text('import runpy,sys;sys.argv=sys.argv[1:];runpy.run_path(sys.argv[0],run_name="__main__")')
            scripts={'success_test.py':'import unittest\nclass T(unittest.TestCase):\n def test_ok(self):self.assertTrue(True)\nunittest.main()\n',
                     'failure_test.py':'import unittest\nclass T(unittest.TestCase):\n def test_bad(self):self.assertTrue(False)\nunittest.main()\n',
                     'timeout_test.py':'import time;print("started",flush=True);time.sleep(10)'}
            for name,body in scripts.items():(tests/name).write_text(body)
            results=[suite.run_entry(root,tests/name,logs,1) for name in scripts]
            self.assertEqual([r['status'] for r in results],['PASS','FAIL','TIMEOUT'])
            self.assertEqual([r['reported_unittest_cases'] for r in results],[1,1,0])
            self.assertIn('FAILED',(logs/'failure_test.py.log').read_text())
            self.assertIn('started',(logs/'timeout_test.py.log').read_text())

    def test_database_guard_blocks_a_non_synthetic_path_before_sqlite_opens_it(self):
        # The installed process-wide guard already restricts writes to TEMP.
        outside=Path(__file__).parent.parent/'never_open_this_private.db'
        self.assertFalse(outside.exists())
        with self.assertRaisesRegex(AssertionError,'Non-synthetic'):
            sqlite3.connect(outside)
        self.assertFalse(outside.exists())
        with sqlite3.connect(':memory:') as c:
            self.assertEqual(c.execute('select 1').fetchone()[0],1)

    def test_network_guard_blocks_real_socket_connection(self):
        import socket
        with self.assertRaisesRegex(AssertionError,'Network disabled'):
            socket.create_connection(('127.0.0.1',9),timeout=.01)


if __name__=='__main__':unittest.main()
