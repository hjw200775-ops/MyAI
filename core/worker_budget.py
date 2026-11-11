"""Nonblocking admission; no waiting threads and no queued work."""
import threading

class WorkerCapacityError(RuntimeError):
    pass

class WorkerBudget:
    def __init__(self, limit=4):
        self.limit = limit
        self.active = 0
        self.closed = False
        self._lock = threading.Lock()

    def available(self):
        with self._lock:
            return not self.closed and self.active < self.limit

    def close(self):
        with self._lock:
            self.closed = True

    def thread(self, factory, *, target, args=(), **kwargs):
        budget = self
        class Starter:
            def start(self):
                with budget._lock:
                    if budget.closed or budget.active >= budget.limit:
                        raise WorkerCapacityError('worker capacity reached')
                    budget.active += 1
                released = False
                def release():
                    nonlocal released
                    with budget._lock:
                        if not released:
                            released = True
                            budget.active -= 1
                def run():
                    try:
                        target(*args)
                    finally:
                        release()
                try:
                    return factory(target=run, **kwargs).start()
                except BaseException:
                    release()
                    raise
        return Starter()
