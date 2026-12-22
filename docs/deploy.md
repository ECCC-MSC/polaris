# Deploy

Run Polaris with Docker Compose on a deploy host that can reach the forecast
FST tree and (optionally) sits behind a reverse proxy.

## Prerequisites

- SSH access to the deploy host
- Rootless Docker (or equivalent) for the deploy account
- Checkouts of polaris and sibling libraries (`aether`, `boreal-io`, …) readable
  by the container via a data mount
- Set `GDPS_FST_DIR` (or `gdps_fst_dir` / `ops_suites_root` in `site.local.yaml`)
  to the GDPS pressure FST directory for the run you want to serve

## Build and start

```bash
cd /path/to/polaris
export GDPS_FST_DIR=/path/to/gdps/.../pres
export OPS_DATA_MOUNT=/path/to/ops-data   # host path bind-mounted read-only
make build
```

The container listens on port **8741**. Direct URL: `http://<deploy-host>:8741/`

Public URL (after the proxy block below): set `POLARIS_PUBLIC_URL`
(example shape: `https://example.example/polaris/`).

## Reverse proxy (Apache example)

Paste inside the TLS vhost that should expose Polaris. Replace placeholders:

- `POLARIS_PROXY_UPSTREAM` — host:port of the container (often `127.0.0.1:8741`
  or the deploy hostname:8741)
- Public path prefix — `/polaris/` below

```apache
# polaris — GDPS deck.gl globe on port 8741
ProxyPass /polaris/ http://POLARIS_PROXY_UPSTREAM/
ProxyPassReverse /polaris/ http://POLARIS_PROXY_UPSTREAM/

RewriteEngine On
RewriteCond %{HTTP:Upgrade} websocket [NC]
RewriteCond %{HTTP:Connection} upgrade [NC]
RewriteRule ^/polaris/(.*)$ ws://POLARIS_PROXY_UPSTREAM/$1 [P,L]
```

Reload Apache after editing the vhost.
