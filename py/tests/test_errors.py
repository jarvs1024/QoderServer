from __future__ import annotations

import pytest
from src.errors import classify_result_error, should_retry_result, classify_sdk_exception, RetryDecision


class FakeResult:
    def __init__(self, subtype='success', is_error=False, error_code=None, errors=None):
        self.subtype = subtype
        self.is_error = is_error
        self.error_code = error_code
        self.errors = errors


class TestClassifyResultError:
    def test_transient_500(self):
        r = classify_result_error(FakeResult(error_code=500))
        assert r['retryable'] is True
        assert r['category'] == 'transient'

    def test_transient_10408(self):
        r = classify_result_error(FakeResult(error_code=10408))
        assert r['retryable'] is True

    def test_auth_expired(self):
        r = classify_result_error(FakeResult(error_code=105))
        assert r['retryable'] is False
        assert r['category'] == 'auth_expired'

    def test_quota_exhausted(self):
        for code in [110, 113, 114, 115, 116, 117, 118, 119, 122]:
            r = classify_result_error(FakeResult(error_code=code))
            assert r['retryable'] is False
            assert r['category'] == 'quota_exhausted'

    def test_input_error(self):
        for code in [406, 416, 430, 80411, 80412]:
            r = classify_result_error(FakeResult(error_code=code))
            assert r['retryable'] is False
            assert r['category'] == 'input_error'

    def test_max_turns_code(self):
        r = classify_result_error(FakeResult(error_code=47902))
        assert r['category'] == 'max_turns'

    def test_max_turns_subtype(self):
        r = classify_result_error(FakeResult(subtype='error_max_turns'))
        assert r['category'] == 'max_turns'

    def test_budget_exceeded(self):
        r = classify_result_error(FakeResult(subtype='error_max_budget_usd'))
        assert r['category'] == 'budget_exceeded'

    def test_custom_model_error(self):
        for code in [100400, 100401, 100403]:
            r = classify_result_error(FakeResult(error_code=code))
            assert r['category'] == 'custom_model_error'

    def test_unknown_error_code(self):
        r = classify_result_error(FakeResult(error_code=99999))
        assert r['retryable'] is False
        assert r['category'] == 'unknown'


class TestShouldRetryResult:
    def test_retryable_within_limit(self):
        d = should_retry_result(FakeResult(error_code=500), attempt=0)
        assert d.should_retry is True
        assert d.wait_ms > 0

    def test_no_retry_at_max(self):
        d = should_retry_result(FakeResult(error_code=500), attempt=2)
        assert d.should_retry is False

    def test_no_retry_non_retryable(self):
        d = should_retry_result(FakeResult(error_code=105), attempt=0)
        assert d.should_retry is False


class TestClassifySdkException:
    def test_generic_exception(self):
        r = classify_sdk_exception(ValueError('test error'))
        assert r['type'] == 'ValueError'
        assert r['fatal'] is False
        assert 'test error' in r['description']

    def test_auth_not_configured(self):
        e = Exception('auth')
        e.code = 'auth_not_configured'
        r = classify_sdk_exception(e)
        assert r['fatal'] is True
        assert r['type'] == 'auth_not_configured'
