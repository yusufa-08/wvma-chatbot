"""Opt-in integration smoke test against a dedicated, empty Redis instance.

Set WVMA_TEST_REDIS_URI to the URI of an isolated disposable test instance.
This test consumes quota keys and must never run against staging or production.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from security import BudgetLimiter, load_settings


def main():
    uri = os.environ["WVMA_TEST_REDIS_URI"]
    settings = load_settings({
        "WVMA_ENV": "test",
        "RATE_LIMIT_STORAGE_URI": uri,
        "RATE_LIMIT_SECRET": "disposable-test-only-not-production-secret",
        "ASK_LIMIT_PER_MINUTE": "1",
        "ASK_GLOBAL_PER_MINUTE": "2",
        "AI_GLOBAL_PER_DAY": "1",
    })
    first, second = BudgetLimiter(settings), BudgetLimiter(settings)
    assert first.available() and second.available()
    assert first.allow_request("192.0.2.1")
    assert not second.allow_request("192.0.2.1")
    assert second.allow_request("192.0.2.2")
    assert not first.allow_request("192.0.2.3")
    assert first.allow_ai("192.0.2.1")
    assert not second.allow_ai("192.0.2.2")
    print("Redis smoke passed: two independent Redis connections share client and global quotas.")


if __name__ == "__main__":
    main()
