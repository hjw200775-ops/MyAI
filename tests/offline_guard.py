"""Fail closed before any real socket or non-synthetic SQLite connection."""
import os
from pathlib import Path


def install_audit_guard(root):
    import sys
    root = Path(root).resolve()
    counts = {'sqlite_connections': 0, 'network_blocked': 0, 'database_blocked': 0}

    def audit(event, args):
        if event in ('socket.connect', 'socket.sendto'):
            counts['network_blocked'] += 1
            raise AssertionError('Network disabled during offline tests')
        if event == 'sqlite3.connect':
            name = os.fspath(args[0])
            if name != ':memory:' and (name.startswith('file:') or
                    not Path(name).resolve().is_relative_to(root)):
                counts['database_blocked'] += 1
                raise AssertionError('Non-synthetic database disabled during offline tests')
            counts['sqlite_connections'] += 1

    sys.addaudithook(audit)
    return counts
