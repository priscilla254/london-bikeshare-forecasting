"""A small GET-with-retries helper shared by the TfL and weather fetchers.

Retry policy:
- Retry on network errors (timeouts, dropped connections) and on "try again
  later" HTTP codes (429 rate-limited, 5xx server errors).
- Wait with exponential backoff: backoff, 2*backoff, 4*backoff, ...
- Any other error (e.g. 404, 401) is not going to fix itself, so fail at once.
"""

import logging
import time
from collections.abc import Callable
from typing import Any

import requests

from bikeshare import config

log = logging.getLogger(__name__)


class FetchError(RuntimeError):
    """Raised when an API cannot be reached or keeps returning errors."""


def get_json(
    session: requests.Session,
    url: str,
    params: dict[str, Any] | None = None,
    *,
    timeout: float = config.HTTP_TIMEOUT_SECONDS,
    max_attempts: int = config.HTTP_MAX_ATTEMPTS,
    backoff: float = config.HTTP_BACKOFF_SECONDS,
    sleep: Callable[[float], None] | None = None,  # injectable so tests don't wait
) -> Any:
    """GET `url` and return the decoded JSON body, retrying transient failures."""
    # Look up time.sleep at call time (not as a default argument) so tests can patch it.
    sleep = sleep or time.sleep
    last_problem = ""
    for attempt in range(1, max_attempts + 1):
        try:
            response = session.get(url, params=params, timeout=timeout)
        except (requests.ConnectionError, requests.Timeout) as exc:
            last_problem = f"network error: {exc}"
        else:
            if response.status_code == 200:
                return response.json()
            if response.status_code not in config.RETRY_STATUS_CODES:
                # Permanent error: retrying will not help.
                raise FetchError(
                    f"GET {url} failed with HTTP {response.status_code}: {response.text[:200]}"
                )
            last_problem = f"HTTP {response.status_code}"

        if attempt < max_attempts:
            wait = backoff * 2 ** (attempt - 1)
            log.warning(
                "GET %s attempt %d/%d failed (%s); retrying in %.0fs",
                url,
                attempt,
                max_attempts,
                last_problem,
                wait,
            )
            sleep(wait)

    raise FetchError(f"GET {url} failed after {max_attempts} attempts ({last_problem})")
