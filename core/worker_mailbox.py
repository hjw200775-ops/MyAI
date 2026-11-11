"""Atomic shutdown barrier for unbounded worker result mailboxes."""
import queue
import threading

class CloseableQueue(queue.Queue):
    """Unbounded worker mailbox; close and publish share one atomic barrier."""

    def __init__(self):
        super().__init__()
        self._publish_lock = threading.Lock()
        self._closed = False

    def put(self, item, block=True, timeout=None):
        with self._publish_lock:
            if not self._closed:
                super().put(item, block, timeout)

    def close(self):
        with self._publish_lock:
            self._closed = True
            while True:
                try:
                    self.get_nowait()
                except queue.Empty:
                    break


