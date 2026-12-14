# Security Policy

## Reporting a Vulnerability

If you discover a security issue in LoreLock Studio (for example: path traversal, authentication/RBAC bypass, XSS, secret leakage, or CSRF), please open a private security advisory on GitHub rather than disclosing exploit details publicly until a fix is available.

## Safe Deployment & Secret Hygiene

- **Encrypted Windows API Key Vault:** When you enter API keys in LoreLock Studio Settings, they are encrypted at rest with Windows DPAPI (`CryptProtectData`) inside `work/_secrets.vault.json` (or `%LOCALAPPDATA%\LoreLock\work\_secrets.vault.json` in desktop mode). On Linux/macOS, secrets are stored in `work/_secrets.vault.json` with `0600` file permissions (OS-level keyring encryption is Windows DPAPI only). When running from source with `.env`, keep keys exclusively inside your local `.env` file (which is gitignored). Never commit `.env` or paste raw keys into code, tests, or GitHub issues.
- **Localhost & WebSocket Anti-Hijacking:** In default loopback mode (`127.0.0.1` / `localhost`), LoreLock Studio enforces `Host` header validation (DNS-rebinding protection) plus `Origin` and `Sec-Fetch-Site` checks on mutating `/api/*` requests and WebSocket upgrades (`/api/ws/collab/*`) so external websites open in other browser tabs cannot issue cross-origin commands or read/edit chapters.
- **LAN, Docker & SSO Mode:** When exposing LoreLock Studio outside `127.0.0.1` (`--host 0.0.0.0` or `.\lorelock.ps1 -Lan`):
  - Multi-user RBAC authentication is **required by default** in LAN mode (`--require-auth` or `.\lorelock.ps1 auth init`; `--allow-insecure-lan` is required to override).
  - First-admin bootstrap (`/api/auth/setup`) on LAN, Docker, or proxy-exposed servers requires a one-time `setup_token` (printed to the server console or configured via `LORELOCK_SETUP_TOKEN`), or offline initialization via `lorelock auth init`.
  - SSO / OIDC logins (`ensure_sso_user`) are isolated by `sso_sub` (and verified email for header SSO) and cannot take over local password accounts or other SSO users with matching usernames.
  - The provided `docker-compose.yml` binds port `8765` strictly to `127.0.0.1`, and `Caddyfile.example` strips client-supplied SSO proxy headers before forwarding.
  - Use HTTPS (`--tls` for local self-signed TLS 1.2+, or run behind a TLS-terminating reverse proxy such as Caddy) and consider `--rate-limit-rpm` to throttle traffic.
- **Private Workspaces:** Keep personal manuscripts, translations, and catalogs inside the gitignored `raw/`, `work/`, `library/`, and `catalog.json` paths.
