"""Low-level HTTP client for Audi Connect API calls."""

import asyncio
import json
import logging
import time
from collections.abc import Callable
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from aiohttp import ClientError, ClientResponse, ClientResponseError, ClientSession
from aiohttp.hdrs import METH_GET
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from .exceptions import CommandResponseError, RequestTimeoutError

TIMEOUT = 30
MAX_RETRIES = 3
RATE_LIMIT_BACKOFF = 3600
_LOGGER = logging.getLogger(__name__)
_transport_error = retry_if_exception_type((RequestTimeoutError, ConnectionError, OSError))


def _retry_transport_failure(state: RetryCallState) -> bool:
    # Only the vehicle layer knows which physical commands are safe to repeat.
    if state.kwargs.get("single_attempt"):
        return False
    return _transport_error(state)


class AudiAPI:
    HDR_XAPP_VERSION: str = "4.31.0"
    HDR_USER_AGENT: str = (
        "Android/4.31.0 (Build 800341641.root project "
        "'myaudi_android'.ext.buildTime) Android/13"
    )

    def __init__(self, session: ClientSession, proxy: str | None = None):
        self._token: dict | None = None
        self._xclient_id: str | None = None
        self._session = session
        self._proxy: dict | None = {"http": proxy, "https": proxy} if proxy else None

        self._rate_limit_until = 0.0
        self._rate_limit_error: ClientResponseError | None = None
        # None marks dispatch; only the numeric status is shared on receipt.
        self.observe_http: Callable[[int | None], None] | None = None

    def _notify_http(self, status: int | None) -> None:
        if self.observe_http is not None:
            try:
                self.observe_http(status)
            except Exception:
                # Instrumentation must never cause a retry or hide a command ACK.
                _LOGGER.warning("HTTP instrumentation unavailable")

    @property
    def retry_after(self) -> float:
        return max(0.0, self._rate_limit_until - time.monotonic())

    def _set_rate_limit(self, response: ClientResponse) -> None:
        delay = RATE_LIMIT_BACKOFF
        value = response.headers.get("Retry-After", "")
        try:
            delay = max(delay, int(value))
        except ValueError:
            try:
                until = parsedate_to_datetime(value)
                delay = max(delay, (until - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
        self._rate_limit_until = time.monotonic() + delay
        self._rate_limit_error = ClientResponseError(
            response.request_info, response.history, status=429,
            message="Audi rate limit reached; requests paused", headers=response.headers,
        )

    def use_token(self, token: dict | None) -> None:
        self._token = token

    def set_xclient_id(self, xclient_id: str | None) -> None:
        self._xclient_id = xclient_id

    @retry(
        stop=stop_after_attempt(MAX_RETRIES),
        wait=wait_exponential(multiplier=1, min=1, max=10),
        retry=_retry_transport_failure,
        reraise=True,
    )
    async def request(
        self,
        method: str,
        url: str,
        data: Any,
        headers: dict | None = None,
        raw_reply: bool = False,
        raw_contents: bool = False,
        rsp_wtxt: bool = False,
        *,
        single_attempt: bool = False,
        command_ack: bool = False,
        **kwargs: Any,
    ) -> dict | bytes | ClientResponse | tuple[ClientResponse, str]:
        if self.retry_after and self._rate_limit_error is not None:
            raise self._rate_limit_error
        if single_attempt:
            # A 307/308 redirect would otherwise replay the POST outside Tenacity.
            kwargs["allow_redirects"] = False
        reading_ack = False
        try:
            async with asyncio.timeout(TIMEOUT):
                self._notify_http(None)
                async with self._session.request(
                    method, url, headers=headers, data=data, **kwargs
                ) as response:
                    self._notify_http(response.status)
                    if response.status == 429:
                        self._set_rate_limit(response)
                        # OAuth and GraphQL classify the first response themselves.
                        if not rsp_wtxt:
                            raise self._rate_limit_error
                    if raw_reply:
                        return response

                    if rsp_wtxt:
                        txt = await response.text()
                        return response, txt

                    elif raw_contents:
                        return await response.read()

                    elif command_ack and response.status in (200, 202, 204, 207):
                        # Only final vehicle commands can omit a JSON response.
                        # The preceding security-token exchange must stay strict.
                        reading_ack = True
                        if response.status == 204:
                            return {}
                        try:
                            body = await response.text()
                            if not body.strip() and response.status in (200, 202):
                                return {}
                            return json.loads(body)
                        except (ClientError, OSError, ValueError) as exc:
                            raise CommandResponseError() from exc

                    elif response.status in (200, 202, 207):
                        raw_body = await response.text()
                        return json.loads(raw_body)

                    else:
                        raise ClientResponseError(
                            response.request_info,
                            response.history,
                            status=response.status,
                            message=response.reason,
                        )

        except TimeoutError:
            if reading_ack:
                raise CommandResponseError() from None
            raise RequestTimeoutError(f"Request timed out after {TIMEOUT}s: {url}")

    async def get(self, url: str, raw_reply: bool = False, raw_contents: bool = False, **kwargs: Any) -> Any:
        headers = self._get_headers()
        return await self.request(
            METH_GET, url, data=None, headers=headers,
            raw_reply=raw_reply, raw_contents=raw_contents, **kwargs,
        )

    def _get_headers(self) -> dict[str, str]:
        data = {
            "Accept": "application/json",
            "Accept-Charset": "utf-8",
            "X-App-Version": self.HDR_XAPP_VERSION,
            "X-App-Name": "myAudi",
            "User-Agent": self.HDR_USER_AGENT,
        }
        if self._token is not None:
            data["Authorization"] = "Bearer " + self._token.get("access_token")
        if self._xclient_id is not None:
            data["X-Client-ID"] = self._xclient_id
        return data
