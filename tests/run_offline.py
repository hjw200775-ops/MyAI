import os
import runpy
import socket
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

def forbidden(*args, **kwargs):
    raise AssertionError('Network disabled during offline tests')

socket.socket.connect = forbidden
socket.create_connection = forbidden
os.environ['MYAI_LOAD_DOTENV'] = '0'
with tempfile.TemporaryDirectory() as folder:
    os.environ['MYAI_DB_PATH'] = str(Path(folder) / 'memory.db')
    os.environ['MYAI_DATA_DIR'] = str(Path(folder) / 'data')
    os.environ['MYAI_SETTINGS_PATH'] = str(Path(folder) / 'settings.json')
    os.environ['MYAI_UI_PREFS_PATH'] = str(Path(folder) / 'ui_prefs.json')
    target = sys.argv[1]
    sys.argv = [target]
    runpy.run_path(target, run_name='__main__')
