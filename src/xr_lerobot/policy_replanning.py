"""Single inference producer with a bounded, replaceable result slot."""
import threading


class LatestPrediction:
    def __init__(self, predict, stop, closing):
        self.predict = predict
        self.stop = stop
        self.closing = closing
        self.condition = threading.Condition()
        self.latest = None
        self.last_result = None
        self.error = None
        self.halt = threading.Event()
        self.thread = threading.Thread(target=self._run, name='policy-replanning', daemon=True)
        self.thread.start()

    def _run(self):
        while not (self.halt.is_set() or self.stop.is_set() or self.closing.is_set()):
            try:
                result = self.predict()
            except Exception as exc:
                with self.condition:
                    self.error = exc
                    self.condition.notify_all()
                return
            with self.condition:
                if self.halt.is_set() or self.stop.is_set() or self.closing.is_set():
                    return
                self.latest = result
                self.last_result = result
                self.condition.notify_all()
            self.halt.wait(.02)

    def take(self, timeout=.05):
        with self.condition:
            if self.latest is None and self.error is None:
                self.condition.wait(timeout)
            if self.error is not None:
                raise self.error
            result, self.latest = self.latest, None
            return result

    def ready(self):
        with self.condition:
            return self.latest is not None or self.error is not None

    def snapshot(self):
        with self.condition:
            if self.error is not None:raise self.error
            return self.last_result

    def close(self):
        self.halt.set()
        self.thread.join(timeout=30)
        if self.thread.is_alive():
            raise RuntimeError('策略重规划线程未结束')
