from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from typing import Any

RETRYABLE_CODES = {500, 10408, 10500, 10605}
MAX_RETRIES = 2
BASE_DELAY_MS = 1000


@dataclass
class RetryDecision:
    should_retry: bool
    wait_ms: int = 0
    reason: str = ''


def classify_result_error(result: Any) -> dict[str, Any]:
    error_code = getattr(result, 'error_code', None)
    subtype = getattr(result, 'subtype', 'unknown')
    errors = getattr(result, 'errors', None) or []

    if error_code is not None and error_code in RETRYABLE_CODES:
        return {'category': 'transient', 'retryable': True, 'description': f'Transient error {error_code}'}

    if error_code is not None:
        if error_code == 105:
            return {'category': 'auth_expired', 'retryable': False, 'description': 'Authentication expired'}
        if error_code in {110, 113, 114, 115, 116, 117, 118, 119, 122}:
            return {'category': 'quota_exhausted', 'retryable': False, 'description': f'Quota error {error_code}'}
        if error_code in {406, 416, 430, 80411, 80412}:
            return {'category': 'input_error', 'retryable': False, 'description': f'Input error {error_code}'}
        if error_code == 47902:
            return {'category': 'max_turns', 'retryable': False, 'description': 'Max turns reached'}
        if error_code in {100400, 100401, 100403}:
            return {'category': 'custom_model_error', 'retryable': False, 'description': f'Custom model error {error_code}'}

    if subtype == 'error_max_budget_usd':
        return {'category': 'budget_exceeded', 'retryable': False, 'description': 'Budget exceeded'}
    if subtype == 'error_max_turns':
        return {'category': 'max_turns', 'retryable': False, 'description': 'Max turns reached'}

    return {'category': 'unknown', 'retryable': False, 'description': '; '.join(errors) if errors else f'Unknown error (subtype: {subtype})'}


def should_retry_result(result: Any, attempt: int) -> RetryDecision:
    if attempt >= MAX_RETRIES:
        return RetryDecision(should_retry=False, reason=f'Max retries ({MAX_RETRIES}) exhausted')
    classification = classify_result_error(result)
    if not classification['retryable']:
        return RetryDecision(should_retry=False, reason=classification['description'])
    jitter = random.random() * BASE_DELAY_MS * 0.3
    wait_ms = int(BASE_DELAY_MS * (2 ** attempt) + jitter)
    return RetryDecision(should_retry=True, wait_ms=wait_ms)


def classify_sdk_exception(error: Exception) -> dict[str, Any]:
    from .logger import get_logger
    logger = get_logger()
    err_name = type(error).__name__

    if err_name == 'AbortError':
        return {'type': 'AbortError', 'fatal': False, 'description': 'Operation aborted'}
    if err_name == 'ProtocolVersionMismatchError':
        return {'type': 'ProtocolVersionMismatchError', 'fatal': True, 'description': f'SDK/CLI protocol mismatch: {error}'}
    if err_name == 'ModelPolicyTimeoutError':
        return {'type': 'ModelPolicyTimeoutError', 'fatal': False, 'description': f'Model policy timeout: {error}'}
    if err_name in ('CLINotFoundError', 'CLIConnectionError', 'ProcessError'):
        logger.error(f'CLI process error: {error}')
        return {'type': err_name, 'fatal': False, 'description': f'CLI error: {error}'}

    code = getattr(error, 'code', None)
    if code == 'auth_not_configured':
        return {'type': 'auth_not_configured', 'fatal': True, 'description': 'No authentication configured'}

    return {'type': err_name, 'fatal': False, 'description': str(error)}


async def sleep_ms(ms: int) -> None:
    await asyncio.sleep(ms / 1000.0)
