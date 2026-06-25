# Zitadel Bridge — HA → Zitadel-protected sibling subdomains

A small Home Assistant custom integration that lets the HA Companion app
reach OIDC-gated dashboards living on sibling subdomains
(`grafana.example.com`, `scrutiny.example.com`, …) without needing the
Companion's WebView to complete an iframe-blocked OIDC login.

It mints a Zitadel-signed access token via a service-account JWT
assertion grant, returns it as a cross-subdomain cookie, and lets
Traefik's existing OIDC middleware (`sevensolutions/traefik-oidc-auth`)
JWKS-verify it through the `AuthorizationCookie` config path. **No
custom validator, no reverse proxy, no HTML rewriting.**

Tested against Zitadel + Traefik. Should work with any IDP whose tokens
can be validated via JWKS by a Traefik forwardAuth that accepts a
cookie-carried JWT (Keycloak, Authelia, others).

---

## Architecture

```
   ┌────────────────────────┐    POST /api/zitadel_bridge/token
   │ HA Companion (WebView) │ ──────► (Authorization: Bearer <HA-token>)
   └─────────┬──────────────┘
             │
             ▼
   ┌──────────────────────────────────────┐
   │ HA + this integration                │
   │  1. Validate HA bearer (built-in)    │
   │  2. JWT-bearer grant at Zitadel      │
   │  3. Set-Cookie: zitadel_token=<jwt>; │
   │     Domain=example.com; SameSite=Lax │
   └──────────────────────────────────────┘
             │
             ▼  (browser stores cookie scoped to *.example.com)
   ┌────────────────────────┐
   │ Card mounts iframe at  │  src="https://grafana.example.com/d/…"
   │ the backend's native   │
   │ URL — cookie travels   │
   └─────────┬──────────────┘
             │
             ▼
   ┌──────────────────────────────────────┐
   │ Traefik OIDC middleware              │
   │  AuthorizationCookie.Name = …        │
   │  → JWKS-verify the token             │
   │  → forward to backend                │
   └──────────────────────────────────────┘
```

All HA Companion users share **one** Zitadel service-account identity —
typically Viewer-tier. Browser users keep their per-user OIDC identity
unchanged because the cookie path runs in parallel with the standard
session-cookie path; no cookie ⇒ regular OIDC redirect.

---

## Installation

### Via HACS (recommended)

1. HACS → ⋮ → **Custom repositories** → add
   `https://github.com/kryptt/ha-zitadel-bridge` as category **Integration**.
2. Install **Zitadel Bridge** from the HACS Integrations list.
3. Restart Home Assistant.
4. Add a few lines to `configuration.yaml` (see [Configure](#configure)).
5. Restart HA once more.

The Lovelace card ships inside the integration and is auto-registered
on every dashboard — you do **not** need to add it to
`lovelace_resources` separately.

### Manual

Copy `custom_components/zitadel_bridge/` into your HA config's
`custom_components/` directory. Same `configuration.yaml` block.

---

## Configure

```yaml
# configuration.yaml
zitadel_bridge:
  issuer: https://zitadel.example.com
  project_audience: "123456789012345678"   # Zitadel project ID
  cookie_domain: example.com               # eTLD+1 — shared by every
                                            # *.example.com subdomain
  # Optional:
  # cookie_name: zitadel_token   # default
  # key_env: ZITADEL_BRIDGE_KEY_JSON  # default — name of env var
```

The service-account JWT key is read from an environment variable
(`ZITADEL_BRIDGE_KEY_JSON` by default). The variable's value must be the
full JSON blob Zitadel issues when you create a Machine User key — i.e.,

```json
{
  "type": "serviceaccount",
  "keyId": "234567890123456789",
  "key": "-----BEGIN RSA PRIVATE KEY-----\n…\n-----END RSA PRIVATE KEY-----\n",
  "userId": "345678901234567890"
}
```

Storing the key as JSON in an env var sidesteps Home Assistant's normal
config validation, which does not handle multi-line PEM well.

---

## Zitadel setup

1. Create a **Machine User** under your project's organization. Username
   doesn't matter; "ha-companion-bridge" works.
2. Create a **JSON key** for that user (Zitadel UI: User → Keys → Add →
   type *JSON*). Save the downloaded JSON — this is the value of
   `ZITADEL_BRIDGE_KEY_JSON`.
3. Grant the user the role you want it to carry (e.g., `viewer`) on the
   project that owns the backend dashboards. The token's role claims
   are what your backends (Grafana, etc.) map to their internal roles.

Zitadel issues a 12-hour access token by default; the integration sets
`Max-Age` to match.

---

## Traefik wiring

Add `AuthorizationCookie` to the OIDC middleware that protects each
backend you want the Companion to reach:

```yaml
apiVersion: traefik.io/v1alpha1
kind: Middleware
metadata:
  name: my-oidc
spec:
  plugin:
    oidc-auth:
      Provider:
        Url: "https://zitadel.example.com"
        ClientId: "<your browser-flow client>"
        ValidAudience: "123456789012345678"
      AuthorizationHeader:
        Name: "Authorization"        # existing — for service-to-service
      AuthorizationCookie:
        Name: "zitadel_token"        # NEW — for the Companion cookie path
```

The plugin reads the cookie when present, JWKS-validates the JWT, and
forwards. Browser users without the cookie continue through the
existing session-cookie / redirect-to-Zitadel flow unchanged.

For backends that do their own OAuth in-app (Grafana with
`auth.generic_oauth`), a parallel middleware that only fires when the
cookie is present and templates an upstream header (e.g.
`X-Webauth-User`) for the app's `auth.proxy` to consume:

```yaml
apiVersion: traefik.io/v1alpha1
kind: Middleware
metadata:
  name: grafana-ha-cookie-bridge
spec:
  plugin:
    oidc-auth:
      Provider: { … }
      AuthorizationCookie:
        Name: "zitadel_token"
      BypassAuthenticationRule: "!HeaderRegexp(`Cookie`, `zitadel_token=`)"
      Headers:
        - Name: "X-Webauth-User"
          Value: >-
            {{ if .claims.preferred_username -}}
              {{ .claims.preferred_username }}
            {{- else -}}
              {{ .claims.client_id }}
            {{- end }}
          IncludeWhen: "Always"
```

---

## Using the card

In any Lovelace dashboard:

```yaml
type: custom:zitadel-bridge-iframe-card
url: https://grafana.example.com/d/cluster-health-overview/cluster-health-overview?kiosk=true
```

Optional sizing — pick one, or omit both to fill the parent (works
beautifully in `panel: true` views on portrait phone screens):

```yaml
# Fixed aspect ratio (padding-top hack):
aspect_ratio: "16:9"

# Explicit height:
height: "calc(100vh - 56px)"
```

---

## Caveats

- **Nabu Casa remote bypasses Traefik.** When the HA Companion connects
  via the Nabu Casa relay (off-LAN by default), HTTP requests are
  forwarded straight to HA's own web server — Traefik never sees the
  cookie path. The integration's token endpoint works (HA serves it
  natively), but the iframe loads still go through Nabu Casa to HA,
  not to your sibling subdomains. This integration only works when the
  Companion is configured to use the LAN/VPN URL.
- **Identity collapse.** Every Companion user appears to your backends
  as the same Zitadel service account. Acceptable for read-only
  dashboards; reconsider for anything that benefits from per-user
  attribution.
- **Cross-subdomain cookie.** The cookie is `Domain=<configured>`. Every
  subdomain of that domain will receive it on iframe loads from the
  same site. Don't pick a domain you don't fully own.

---

## Lessons that survived an earlier, larger design

This was originally going to be a standalone reverse-proxy service
(`ha-bearer-proxy`, Rust + axum) that path-mounted backends under
`/proxy/<svc>/` on HA's domain, minted its own HMAC-signed cookies, and
rewrote response HTML to fix Grafana's `<base href>` and `appSubUrl`.
~500 lines of Rust. It worked. We deleted it.

The driver was a single insight: the OIDC middleware *already* knows
how to JWKS-validate JWTs (`sevensolutions/traefik-oidc-auth`'s
`AuthorizationCookie` config path). Every cookie/token primitive we
wrote ourselves was duplicating what Traefik already did, correctly,
with no spoofing surface. Path-mounting then forced HTML rewriting we
also didn't need.

Things specifically worth remembering, recorded here because they
caught us mid-flight:

- **HA Companion's WebView does NOT auto-inject an `Authorization`
  header.** The token reaches HA's frontend via a JS bridge
  (`evaluateJavascript("setExternalAuth(…)")`), not via
  `shouldInterceptRequest`. So a card-side `fetch()` is the only place
  the HA bearer token is accessible from inside an iframe context.
- **Spoofable header bypass is a real security pitfall.** Traefik's
  OIDC plugin supports a `BypassAuthenticationRule` matching arbitrary
  headers — easy to write, easy for a client to forge. The
  `AuthorizationCookie` path is better: the cookie content is a
  cryptographically-signed JWT validated against the IDP's JWKS, not a
  rule on a string the client can supply.
- **`SameSite=Lax` + `Domain=<eTLD+1>` does carry on iframe loads**
  when the embedding page is same-site. The Companion's WebView treats
  cross-subdomain iframes within the same site exactly like browsers
  do.
- **HA's `generic_oauth` integration is for HA login**, not a token
  store you can drain at runtime. If your HA users authenticate
  locally (the default), they have no Zitadel refresh token to
  exchange. Per-user identity through this bridge therefore requires
  Zitadel impersonation / delegation grants, or switching HA login to
  Zitadel OIDC. Service-account identity is the path of least
  resistance — that's why this integration ships with that as the
  only mode.

---

## License

MIT — see [LICENSE](LICENSE).
