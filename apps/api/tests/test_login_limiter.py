from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from app.login_limiter import LoginLimiter


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_account_is_blocked_after_five_failures_until_the_window_passes():
    clock = Clock()
    limiter = LoginLimiter(clock=clock)
    assert [limiter.start("10.0.0.1", "a@x.vn") for _ in range(5)] == [0] * 5
    wait = limiter.start("10.0.0.1", "a@x.vn")
    assert 890 < wait <= 901
    # Someone else at the same address, and the same account from elsewhere, are not held up
    assert limiter.start("10.0.0.1", "b@x.vn") == 0
    assert limiter.start("10.0.0.2", "a@x.vn") == 0
    # Being refused does not extend the wait
    clock.now += wait
    assert limiter.start("10.0.0.1", "a@x.vn") == 0


def test_made_up_accounts_do_not_lock_out_others_at_the_same_address():
    limiter = LoginLimiter(clock=Clock())
    for i in range(200):
        assert limiter.start("10.0.0.1", f"user{i}@x.vn") == 0
    assert limiter.start("10.0.0.1", "real@x.vn") == 0


def test_success_forgets_earlier_failures():
    limiter = LoginLimiter(clock=Clock())
    for _ in range(3):
        for _ in range(4):
            assert limiter.start("10.0.0.1", "a@x.vn") == 0
        limiter.succeeded("10.0.0.1", "a@x.vn")


def test_parallel_guesses_cannot_pass_the_limit():
    limiter = LoginLimiter()
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda _i: limiter.start("10.0.0.1", "a@x.vn"), range(200)))
    assert results.count(0) == 5


def test_expired_entries_are_dropped_when_there_are_many():
    clock = Clock()
    limiter = LoginLimiter(clock=clock)
    limiter.MAX_KEYS = 50
    for i in range(60):
        limiter.start(f"10.0.0.{i}", "a@x.vn")
    clock.now += 10_000
    limiter.start("10.0.1.1", "a@x.vn")
    assert len(limiter._attempts) == 1
