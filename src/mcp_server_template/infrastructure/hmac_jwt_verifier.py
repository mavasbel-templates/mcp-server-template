"""mcp-infrastructure: TokenVerifierPort (OIDC-shape) adapter, HS256 via standard-library hmac.

The key is read through a callable on every verify so a missing secret does not block startup.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mcp_server_template.application.ports import ClockPort
from mcp_server_template.domain.secrets import Secret
from mcp_server_template.domain.token import verify_hs256


class HmacJwtVerifier:
    def __init__(
        self, secret: Callable[[], Secret], issuer: str, audience: str, clock: ClockPort
    ) -> None:
        self._secret = secret
        self._issuer = issuer
        self._audience = audience
        self._clock = clock

    def verify(self, token: str) -> dict[str, Any]:
        key = self._secret().reveal().encode()
        return verify_hs256(token, key, self._issuer, self._audience, self._clock.now())
