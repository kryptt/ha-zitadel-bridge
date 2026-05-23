"""Mint a Zitadel access token cookie so the HA Companion can reach
OIDC-gated dashboards on sibling subdomains of a shared domain.

Pairs with Traefik's traefik-oidc-auth `AuthorizationCookie` config —
no custom token validator is needed; Traefik JWKS-verifies the token
the same way it verifies its own session cookies.

See https://github.com/kryptt/ha-zitadel-bridge for the full setup.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

import aiohttp
import jwt
import voluptuous as vol
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

_LOGGER = logging.getLogger(__name__)

DOMAIN = "zitadel_bridge"

CONF_ISSUER = "issuer"
CONF_PROJECT_AUDIENCE = "project_audience"
CONF_COOKIE_DOMAIN = "cookie_domain"
CONF_COOKIE_NAME = "cookie_name"
CONF_KEY_ENV = "key_env"

DEFAULT_COOKIE_NAME = "zitadel_token"
DEFAULT_KEY_ENV = "ZITADEL_BRIDGE_KEY_JSON"

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Required(CONF_ISSUER): cv.url,
                vol.Required(CONF_PROJECT_AUDIENCE): cv.string,
                vol.Required(CONF_COOKIE_DOMAIN): cv.string,
                vol.Optional(CONF_COOKIE_NAME, default=DEFAULT_COOKIE_NAME): cv.string,
                vol.Optional(CONF_KEY_ENV, default=DEFAULT_KEY_ENV): cv.string,
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)

# Bundled Lovelace card — auto-registered as a frontend module so users
# don't have to manage /config/www/ or .storage/lovelace_resources by hand.
CARD_FILENAME = "zitadel-bridge-iframe-card.js"
CARD_URL_PATH = f"/{DOMAIN}/{CARD_FILENAME}"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    cfg = config.get(DOMAIN, {})

    key_env = cfg.get(CONF_KEY_ENV, DEFAULT_KEY_ENV)
    key_blob = os.environ.get(key_env)
    if not key_blob:
        _LOGGER.error("%s env var not set; integration disabled", key_env)
        return False

    try:
        key = json.loads(key_blob)
    except json.JSONDecodeError as e:
        _LOGGER.error("%s is not valid JSON: %s", key_env, e)
        return False

    for required in ("userId", "keyId", "key"):
        if required not in key:
            _LOGGER.error("%s missing field %r", key_env, required)
            return False

    # 1. Serve the bundled Lovelace card.
    www_dir = Path(__file__).parent / "www"
    if www_dir.is_dir():
        await hass.http.async_register_static_paths(
            [StaticPathConfig(f"/{DOMAIN}", str(www_dir), False)]
        )
        # Card JS registered in lovelace_resources (persistent);
        # add_extra_js_url is session-only and unreliable with Companion caching.
        # add_extra_js_url(hass, CARD_URL_PATH)

    # 2. Register the token-mint endpoint.
    hass.http.register_view(
        MintTokenView(
            key=key,
            issuer=cfg[CONF_ISSUER],
            audience=cfg[CONF_PROJECT_AUDIENCE],
            cookie_name=cfg.get(CONF_COOKIE_NAME, DEFAULT_COOKIE_NAME),
            cookie_domain=cfg[CONF_COOKIE_DOMAIN],
        )
    )

    _LOGGER.info(
        "%s registered: POST /api/%s/token, card=%s",
        DOMAIN,
        DOMAIN,
        CARD_URL_PATH,
    )
    return True


class MintTokenView(HomeAssistantView):
    url = f"/api/{DOMAIN}/token"
    name = f"api:{DOMAIN}:token"
    requires_auth = True  # only authenticated HA users may mint cookies

    def __init__(
        self,
        *,
        key: dict,
        issuer: str,
        audience: str,
        cookie_name: str,
        cookie_domain: str,
    ) -> None:
        self._key = key
        self._issuer = issuer.rstrip("/")
        self._audience = audience
        self._cookie_name = cookie_name
        self._cookie_domain = cookie_domain

    async def post(self, request):
        assertion = jwt.encode(
            {
                "iss": self._key["userId"],
                "sub": self._key["userId"],
                "aud": self._issuer,
                "iat": int(time.time()),
                "exp": int(time.time()) + 60,
            },
            self._key["key"],
            algorithm="RS256",
            headers={"kid": self._key["keyId"]},
        )
        async with aiohttp.ClientSession() as session:
            async with session.post(
                f"{self._issuer}/oauth/v2/token",
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                    "scope": (
                        f"openid profile email "
                        f"urn:zitadel:iam:org:project:id:{self._audience}:aud"
                    ),
                },
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    _LOGGER.warning(
                        "zitadel token mint failed: %s %s",
                        resp.status,
                        body[:200],
                    )
                    return self.json(
                        {"error": "zitadel rejected mint"}, status_code=502
                    )
                payload = await resp.json()

        token = payload["access_token"]
        expires_in = int(payload.get("expires_in", 43200))
        response = self.json({"ok": True, "expires_in": expires_in})
        response.headers["Set-Cookie"] = (
            f"{self._cookie_name}={token}; "
            f"Domain={self._cookie_domain}; Path=/; "
            f"Max-Age={expires_in}; "
            f"HttpOnly; Secure; SameSite=Lax"
        )
        return response
