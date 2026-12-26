import time
from collections import deque
from threading import Lock


class RateLimiter:
    def __init__(self, max_requests=30, time_window=60):
        self.max_requests = max_requests
        self.time_window = time_window
        self.requests = deque()
        self.lock = Lock()


    def wait(self):
        while True:
            with self.lock:
                now = now = time.monotonic()

                while self.requests and now - self.requests[0] >= self.time_window:
                    self.requests.popleft()

                if len(self.requests) < self.max_requests:
                    self.requests.append(now)
                    return

                sleep_for = self.time_window - (now - self.requests[0])

            if sleep_for > 0:
                time.sleep(sleep_for)