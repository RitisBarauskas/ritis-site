from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import httpx

from ritis_api.ports.payments import OrderNotFoundError, PaymentProviderError

BASE_URL = "https://gate.lava.top"


class LavaClient:
    """Lava's public API (https://gate.lava.top/docs/documentation.yaml): JSON over HTTPS, the
    account's key in X-Api-Key.

    Turns transport failures, error statuses and malformed replies into PaymentProviderError.
    Lava's error text is left out of it: it repeats what was sent, a buyer's email included.
    """

    def __init__(self, http: httpx.Client, *, api_key: str, base_url: str = BASE_URL) -> None:
        self._http = http
        self._headers = {"X-Api-Key": api_key, "Accept": "application/json"}
        self._base_url = base_url.rstrip("/")

    def post(self, path: str, body: Mapping[str, object]) -> dict[str, Any]:
        return self._reply(
            path, lambda url: self._http.post(url, json=dict(body), headers=self._headers)
        )

    def get(self, path: str) -> dict[str, Any]:
        return self._reply(path, lambda url: self._http.get(url, headers=self._headers))

    def _reply(self, path: str, send: Callable[[str], httpx.Response]) -> dict[str, Any]:
        try:
            response = send(f"{self._base_url}{path}")
        except httpx.HTTPError as exc:
            raise PaymentProviderError(f"Lava {path}: {type(exc).__name__}") from exc
        if response.status_code == httpx.codes.NOT_FOUND:
            raise OrderNotFoundError(f"Lava {path}: not found")
        if not response.is_success:
            raise PaymentProviderError(
                f"Lava {path}: HTTP {response.status_code}{_fields_named(response)}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise PaymentProviderError(f"Lava {path}: reply is not JSON") from exc
        if not isinstance(payload, dict):
            raise PaymentProviderError(f"Lava {path}: reply is not an object")
        return payload


def _fields_named(response: httpx.Response) -> str:
    """The names of the fields Lava refused, not what it says about them."""
    try:
        details = response.json().get("details")
    except (ValueError, AttributeError):
        return ""
    if not isinstance(details, dict) or not details:
        return ""
    names = sorted(str(name)[:40] for name in details)[:5]
    return f" (fields: {', '.join(names)})"
