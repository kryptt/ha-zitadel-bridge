// zitadel-bridge-iframe-card — bootstraps a Domain=example.com session
// cookie via /api/zitadel_bridge/token, then mounts an iframe at the
// supplied native URL (grafana.example.com/..., scrutiny.example.com/, …).
//
// The cookie is JWKS-validated by Traefik's OIDC middleware via the
// AuthorizationCookie path (your Traefik middleware config). All
// *.example.com subdomains see the same cookie.
//
// Card config:
//   type: custom:zitadel-bridge-iframe-card
//   url: https://grafana.example.com/d/cluster-health-overview/...?kiosk=true
//
// Sizing options (same as the old card):
//   aspect_ratio: "16:9"    # padding-top hack
//   height: "100vh"         # explicit CSS height
//   # neither set → fill parent (panel: true views give us the viewport)

const BOOTSTRAP_PATH = '/api/zitadel_bridge/token';
// Re-bootstrap a bit before Zitadel's 12 h access-token TTL.
const REFRESH_INTERVAL_MS = 11 * 60 * 60 * 1000; // 11 h

class ZitadelBridgeIframeCard extends HTMLElement {
  constructor() {
    super();
    this._config = null;
    this._hass = null;
    this._bootstrapped = false;
    this._refreshTimer = null;
    this._errorMessage = null;
  }

  setConfig(config) {
    if (!config || !config.url) {
      throw new Error('zitadel-bridge-iframe-card: `url` is required');
    }
    this._config = {
      url: config.url,
      aspect_ratio: config.aspect_ratio,
      height: config.height,
    };
    this._render();
  }

  set hass(hass) {
    const firstTime = this._hass === null;
    this._hass = hass;
    if (firstTime) this._bootstrap();
  }

  getCardSize() { return 6; }

  disconnectedCallback() {
    if (this._refreshTimer) {
      clearInterval(this._refreshTimer);
      this._refreshTimer = null;
    }
  }

  async _bootstrap() {
    const token =
      this._hass &&
      this._hass.connection &&
      this._hass.connection.options &&
      this._hass.connection.options.auth &&
      this._hass.connection.options.auth.accessToken;
    if (!token) {
      this._errorMessage = 'No HA access token — is the Companion app logged in?';
      this._render();
      return;
    }
    try {
      const resp = await fetch(BOOTSTRAP_PATH, {
        method: 'POST',
        credentials: 'include',
        headers: { Authorization: 'Bearer ' + token },
      });
      if (!resp.ok) {
        this._errorMessage = `Bootstrap failed: HTTP ${resp.status}`;
        this._render();
        return;
      }
    } catch (err) {
      this._errorMessage = `Bootstrap network error: ${err && err.message ? err.message : err}`;
      this._render();
      return;
    }
    this._errorMessage = null;
    this._bootstrapped = true;
    this._render();
    if (!this._refreshTimer) {
      this._refreshTimer = setInterval(() => this._bootstrap(), REFRESH_INTERVAL_MS);
    }
  }

  _render() {
    if (!this._config) { this.innerHTML = ''; return; }
    if (this._errorMessage) {
      this.innerHTML = `
        <ha-card>
          <div style="padding: 16px; color: var(--error-color, red);">
            <strong>zitadel-bridge-iframe-card</strong><br>
            ${this._escape(this._errorMessage)}
            <button style="margin-top:8px;" id="retry">Retry</button>
          </div>
        </ha-card>`;
      const btn = this.querySelector('#retry');
      if (btn) btn.addEventListener('click', () => this._bootstrap());
      return;
    }
    if (!this._bootstrapped) {
      this.innerHTML = `
        <ha-card><div style="padding: 16px;">
          <ha-circular-progress active></ha-circular-progress>
          Authenticating…
        </div></ha-card>`;
      return;
    }

    if (this._config.aspect_ratio) {
      const [w, h] = String(this._config.aspect_ratio).split(':').map(Number);
      const paddingPct = w > 0 && h > 0 ? ((h / w) * 100).toFixed(4) : 56.25;
      this.innerHTML = `
        <ha-card>
          <div style="position: relative; width: 100%; padding-top: ${paddingPct}%;">
            <iframe src="${this._escape(this._config.url)}"
              style="position: absolute; top: 0; left: 0; width: 100%; height: 100%; border: 0;"
              allow="fullscreen"
              sandbox="allow-scripts allow-same-origin allow-forms allow-popups"></iframe>
          </div>
        </ha-card>`;
      return;
    }

    const cardStyle = this._config.height
      ? `height: ${this._escape(this._config.height)}; display: flex; flex-direction: column;`
      : `height: 100%; display: flex; flex-direction: column;`;
    this.innerHTML = `
      <ha-card style="${cardStyle}">
        <iframe src="${this._escape(this._config.url)}"
          style="flex: 1; width: 100%; min-height: 0; border: 0;"
          allow="fullscreen"
          sandbox="allow-scripts allow-same-origin allow-forms allow-popups"></iframe>
      </ha-card>
      <style>:host { display: block; height: 100%; }</style>`;
  }

  _escape(s) {
    return String(s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }
}

if (!customElements.get('zitadel-bridge-iframe-card')) {
  customElements.define('zitadel-bridge-iframe-card', ZitadelBridgeIframeCard);
}

window.customCards = window.customCards || [];
window.customCards.push({
  type: 'zitadel-bridge-iframe-card',
  name: 'Zitadel Bridge Iframe',
  description: 'Iframe card for OIDC-gated backends; bootstraps via the zitadel_bridge HA integration.',
});
