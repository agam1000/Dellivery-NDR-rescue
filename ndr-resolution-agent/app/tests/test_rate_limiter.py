import time
from unittest.mock import Mock
from app.service.rate_limiter import RateLimiter


def test_rate_limiter_allows_requests_up_to_limit(monkeypatch):
    sleep_mock = Mock()
    monkeypatch.setattr(time, "time",sleep_mock)

    limiter = RateLimiter(max_requests=2, time_window=60)

    limiter.wait()
    limiter.wait()

    sleep_mock.assert_not_called()


def test_rate_limiter_resets_after_window(monkeypatch):
    current_time = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: current_time[0])

    def fake_sleep(seconds):
        current_time[0] += seconds

    sleep_mock = Mock(side_effect=fake_sleep)
    monkeypatch.setattr(time, "sleep", sleep_mock)

    limiter = RateLimiter(max_requests=2, time_window=60)

    limiter.wait()
    limiter.wait()
    limiter.wait()

    sleep_mock.assert_called_once_with(60.0)

def test_rate_limiter_expires_old_requests(monkeypatch):
    current_time = [100.0]

    monkeypatch.setattr(time, "monotonic", lambda: current_time[0])
    monkeypatch.setattr(time, "sleep", lambda seconds: current_time.__setitem__(
        0, current_time[0] + seconds
    ))
    limiter = RateLimiter(max_requests=1, time_window=60)

    limiter.wait()
    current_time[0] = 161.0
    limiter.wait()
    
    assert len(limiter.requests) == 1