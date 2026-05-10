# Fork hardening layer

This fork adds two files on top of the upstream Open Notebook deployment:

| File | Tracked? | Purpose |
|---|---|---|
| [`docker-compose.override.yml`](docker-compose.override.yml) | yes | Auto-merged by `docker compose up`. Layers all hardening on top of upstream `docker-compose.yml`. |
| `.env` | **no** (gitignored) | Holds the actual secret values referenced by `${VAR}` in the override. |

Nothing in upstream files (`docker-compose.yml`, anything under `api/`, `open_notebook/`, `supervisord.conf`) is modified, so future `git pull upstream main` merges should be conflict-free.

The `.env` shipped in this repo is the *real* secret file — regenerate it on a fresh clone using the recipe in **Re-keying / fresh deployment** below.

---

## Threat model

Stack run on a workstation that participates in a Tailscale tailnet. Other devices and people on the tailnet are semi-trusted: they should not be able to reach Open Notebook's data, AI provider keys, or the SurrealDB admin RPC just by being on the same tailnet. Only explicitly-served endpoints (via `tailscale serve`/`funnel`) should be reachable, and those endpoints should require the bearer-token password.

---

## What the override fixes

Each item links back to a finding from the original audit.

### Critical
- **Finding #1 — SurrealDB exposed with `root:root`**
  Upstream maps `8003:8000` (DB on host) and runs `--user root --pass root`. Override sets `ports: !reset []` so the DB has no host port at all (the app reaches it over the internal compose network), and replaces the `command:` to read `${SURREAL_USER}`/`${SURREAL_PASSWORD}` from `.env`.
- **Finding #2 — API has no authentication when `OPEN_NOTEBOOK_PASSWORD` is unset**
  `api/auth.py:32-33` short-circuits the middleware when the var is missing. Override sets `OPEN_NOTEBOOK_PASSWORD` to a 40-char random string from `.env`.
- **Finding #4 — CORS defaults to `*` with credentials reflected**
  Override sets `CORS_ORIGINS` from `.env` to localhost-only by default. When you expose via Tailscale, add the served URL to the `.env` value.

### High
- **Finding #7 — UI/API bound to `0.0.0.0`**
  Override pins both ports to `127.0.0.1` so nothing is reachable on any network interface. Tailnet exposure happens explicitly through `tailscale serve` (see below).
- **Finding #9 — `SURREAL_EXPERIMENTAL_GRAPHQL=true`**
  Override flips it off.

### Encryption key
- **Finding #3 — `OPEN_NOTEBOOK_ENCRYPTION_KEY` checked into `docker-compose.yml`**
  The override reads the key from `.env` instead. **The current value is identical to the one already in upstream `docker-compose.yml`** because rotating it would orphan any AI provider API keys already stored in SurrealDB (encrypted under the old key). To rotate, see **Re-keying** below.

---

## What the override does *not* fix

These need application-code changes that this fork doesn't carry. With API auth + loopback binding + Tailscale ACLs, the practical risk is low, but they are real residual issues:

| Finding | Why not fixed | Mitigation in this layer |
|---|---|---|
| #5 SSRF on source URL ingestion | Requires changes to `api/routers/sources.py` upstream | Only password-holders can submit URLs. SurrealDB is not reachable from outside the compose network. |
| #6 `/docs`, `/openapi.json`, `/redoc` excluded from auth | Requires changes to `api/main.py:175-186` upstream | API not reachable past loopback. Schema disclosure requires already being on the served origin. |
| #8 No rate limiting | Requires app code or a reverse proxy | Tailscale's peer-to-peer encryption + ACL gating limits the attacker pool to authorized tailnet devices. |
| #11 Frontend stores bearer token in `localStorage` | Frontend code change | Same as above. |
| #10 LangGraph SQLite checkpoints unencrypted on disk | App-level | Don't sync `notebook_data/` off-host without disk-level encryption. |

If any of these become unacceptable, the next step is to bake fixes into a custom image (replace `image: lfnovo/open_notebook:v1-latest` with a `build:` block) — but that pulls hardening into the merge surface.

---

## Tailnet exposure recipe

Default config keeps everything on `127.0.0.1`. To expose the UI to your tailnet over HTTPS without re-opening any of the holes above:

```powershell
# Once: bring the stack up locally.
docker compose up -d

# Verify only loopback ports are bound.
docker compose ps
# Expect: 127.0.0.1:5055->5055/tcp, 127.0.0.1:8503->8502/tcp

# Expose the UI via Tailscale serve (HTTPS, gated by your tailnet ACLs).
tailscale serve --bg --https=443 http://127.0.0.1:8503

# Get the URL Tailscale assigned.
tailscale serve status
# Example: https://your-host.your-tailnet.ts.net/ -> http://127.0.0.1:8503

# Add that URL to .env's CORS_ORIGINS, then restart so it takes effect.
# CORS_ORIGINS=http://localhost:8503,http://127.0.0.1:8503,https://your-host.your-tailnet.ts.net
docker compose up -d
```

The frontend talks to the API on the same host. If you also want the API reachable from a remote tailnet device (e.g. for scripts), serve it on a second path:

```powershell
tailscale serve --bg --https=443 --set-path=/api http://127.0.0.1:5055
# Then point NEXT_PUBLIC_API_URL at https://your-host.your-tailnet.ts.net/api
```

Tailscale ACLs (`https://login.tailscale.com/admin/acls`) decide *which* tailnet members can reach this host. The bearer-token password is the second factor.

---

## Re-keying / fresh deployment

If you ever need to rotate any of the secrets, or are setting up a fresh deployment:

```powershell
# Generate two strong secrets (40-char alphanumeric).
$apiPass = -join ((48..57)+(65..90)+(97..122) | Get-Random -Count 40 | %{[char]$_})
$surrealPass = -join ((48..57)+(65..90)+(97..122) | Get-Random -Count 40 | %{[char]$_})
"$apiPass`n$surrealPass"
```

Edit `.env` with the new values. For `OPEN_NOTEBOOK_ENCRYPTION_KEY` specifically — **rotating this orphans every AI provider API key already saved through the UI** (Settings → API Keys). They will become undecryptable. Only rotate when:
- You haven't stored any provider keys yet, or
- You can re-enter every provider key through the UI immediately after rotation.

For SurrealDB, after changing `SURREAL_PASSWORD` you may need to drop and recreate `./surreal_data/` on first run if SurrealDB rejects the new credentials against the existing rocksdb file. SurrealDB's behavior here depends on whether the user record was persisted — verify with `docker compose logs surrealdb` after restart.

---

## Handling upstream merges

Because every change lives in **new files**, `git pull upstream main` should never conflict on hardening. If upstream changes `docker-compose.yml`:

1. Pull as normal.
2. Re-read upstream's `docker-compose.yml` and check whether they have:
   - **Renamed services** (e.g. `surrealdb` → `surreal`) — your override needs the same name.
   - **Added new env vars to the `open_notebook` service** that interact with auth/CORS — review.
   - **Restructured port lists** — `!reset` / `!override` tags should still work but verify with `docker compose config`.
3. Run `docker compose config` and skim the merged output to confirm:
   - SurrealDB has no `ports:` entries.
   - `open_notebook` ports all start with `127.0.0.1:`.
   - `OPEN_NOTEBOOK_PASSWORD` is set in the merged environment.
   - `CORS_ORIGINS` is your value, not `*`.
4. If upstream introduces application-level fixes (e.g. SSRF protection, or stricter auth defaults), simplify this override accordingly — drop env vars whose defaults are now safe.

---

## Verification

After any change to `.env` or `docker-compose.override.yml`:

```powershell
# Render the merged compose config (does not start anything).
docker compose config

# Bring the stack up.
docker compose up -d

# From the host, all three should succeed.
curl http://127.0.0.1:8503/                                 # UI
curl -H "Authorization: Bearer $env:OPEN_NOTEBOOK_PASSWORD" http://127.0.0.1:5055/api/notebooks

# From another tailnet device (assuming `tailscale serve` not yet running),
# all three should fail with connect refused / timeout.
# After `tailscale serve`, the UI URL should work but raw ports should not.
```
