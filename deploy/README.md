# Local Release Deployment (`systemd --user` + Caddy)

Runs an isolated release build of **lit-review** in the background on `127.0.0.1:28101`, routed by Caddy to:

- **`https://lit-review.localhost`** — Angular SPA + `/api/*`
- **`https://api.lit-review.localhost`** — FastAPI backend + Swagger (`/docs`)

Meanwhile, your development ports (`:4200` / `:8000` for `make dev`) remain completely free, and both environments share `.lit_review_index.db`, `.sync_state.json`, `research_focus.json`, `obsidian/`, Zotero, and the Linux keyring.

---

## One-Time Machine Setup

### 1. Create the shared local-services directory & clone the release repo

```bash
mkdir -p ~/.local/share/local-services ~/.config/systemd/user
git clone https://github.com/YOUR_USER/lit-review.git ~/.local/share/local-services/lit-review
```

_(Replace `YOUR_USER` with your GitHub username or `git remote get-url origin`.)_

### 2. Configure Caddy (`tls internal`)

Place service snippets in `/etc/caddy/conf.d/` so `/home/tam` can remain private (`0750`) while the `caddy` system user reads them cleanly:

```bash
sudo mkdir -p /etc/caddy/conf.d
sudo cp deploy/lit-review.caddy /etc/caddy/conf.d/lit-review.caddy
```

Add this single line to `/etc/caddy/Caddyfile`:

```caddyfile
import /etc/caddy/conf.d/*.caddy
```

Trust Caddy's local root CA once (so Chrome & the Chrome extension accept `https://*.localhost`) and reload Caddy:

```bash
sudo caddy trust
sudo systemctl reload caddy
```

### 3. Install and start the `systemd --user` service

Run the initial build + checkout first, then install and enable the unit:

```bash
lit-review deploy --skip-restart
cp deploy/lit-review.service ~/.config/systemd/user/lit-review.service
systemctl --user daemon-reload
systemctl --user enable --now lit-review
```

Verify it is running:

```bash
systemctl --user status lit-review
curl -s https://api.lit-review.localhost/api/papers/ping
```

### 4. Point the Chrome Extension at the Release URLs

1. Open `chrome://extensions` and click **Reload** (`↻`) on **Lit Review Paper Checker** so Chrome picks up the `*.localhost` permissions.
2. Open the extension popup → **Settings** and set:
   - **Backend URL:** `https://api.lit-review.localhost`
   - **Web UI URL:** `https://lit-review.localhost`

---

## Releasing & Updating

1. Bump the unified version and update `CHANGELOG.md`:
   ```bash
   lit-review bump V=0.2.0
   ```
2. Commit, push to GitHub, and create the GitHub Release (tag `v0.2.0`).
3. Deploy the latest GitHub release tag from anywhere:
   ```bash
   lit-review deploy
   ```
   To pin or roll back to a specific tag/branch:
   ```bash
   lit-review deploy REF=v0.1.0
   ```

---

## Useful Commands

```bash
systemctl --user status lit-review
systemctl --user restart lit-review
journalctl --user -u lit-review -f
```
