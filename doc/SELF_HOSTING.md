# Self-Hosting KREUU on Your Dedicated Server (Dell 20 GB RAM / 500 GB NVMe)

This guide takes you from a fresh server to a permanent, production-grade KREUU deployment running:

- **PostgreSQL 17** (all 11 KREUU tables + LangGraph persistent memory, NVMe-tuned)
- **Redis 7** (30-day shared conversation history + Celery broker with AOF persistence)
- **FastAPI API + Full Frontend** (`/app/` web app, `/auth/*`, `/api/orgs/*`, `/webhooks/*`)
- **Celery Worker** (reliable background AI processing & retries that survive restarts)
- **Permanent HTTPS Ingress** via **Cloudflare Named Tunnel** (recommended behind a router, zero open ports) or **Caddy** (public static IP with auto Let's Encrypt HTTPS)

At idle, the entire stack uses **~1–1.5 GB RAM**, leaving **~18 GB RAM** and **500 GB NVMe** for growth, backups, and future AI workloads.

---

## Phase 1: Prepare the Dell Server (Ubuntu Server 24.04 LTS)

If your server doesn't have an OS yet, install **Ubuntu Server 24.04 LTS** (enable OpenSSH Server during install, and use the full 500 GB NVMe).

SSH into your server from your laptop (`ssh <user>@<server-ip>`), then run:

```bash
# 1. Update OS & install essentials
sudo apt update && sudo apt upgrade -y
sudo apt install -y git curl ca-certificates ufw

# 2. Configure firewall (allow SSH; add 80/443 ONLY if using Caddy on a public IP)
sudo ufw allow OpenSSH
sudo ufw enable

# 3. Install Docker Engine + Docker Compose plugin
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
newgrp docker

# Verify Docker & Compose
docker --version
docker compose version
```

---

## Phase 2: Clone KREUU & Configure Secrets

```bash
sudo mkdir -p /opt/kreuu
sudo chown "$USER:$USER" /opt/kreuu
git clone -b develop https://github.com/dyvyneee/KREUU.git /opt/kreuu
cd /opt/kreuu
```

Create your **root `.env`** and **`backend/.env`** files (neither is tracked by git):

```bash
cp .env.example .env
cp backend/.env.example backend/.env
```

Generate strong secrets right on the server:

```bash
# Generate a DB password and JWT secret
openssl rand -hex 24   # use for POSTGRES_PASSWORD and DB_PASSWORD (must match!)
openssl rand -base64 32 # use for SECRET_KEY
```

### Edit `/opt/kreuu/.env`
```ini
POSTGRES_PASSWORD=<your-generated-db-password>
KREUU_BIND_HOST=127.0.0.1

# Fill ONE of these depending on Phase 4:
CLOUDFLARE_TUNNEL_TOKEN=<paste token from Cloudflare Zero Trust>
# KREUU_DOMAIN=kreuu.yourdomain.com
```

### Edit `/opt/kreuu/backend/.env`
```ini
APP_NAME=KREUU
DEBUG=False
SECRET_KEY=<your-generated-secret-key>

# Must match root .env POSTGRES_PASSWORD
DB_USER=kreuu_user
DB_PASSWORD=<your-generated-db-password>
DB_HOST=db
DB_PORT=5432
DB_NAME=kreuu_db

# Production persistence & worker mode (also enforced by docker-compose.prod.yml)
REDIS_URL=redis://redis:6379/0
KREUU_CONVERSATION_STORE=redis
KREUU_DISPATCH_MODE=celery
KREUU_CHECKPOINTER=postgres

# Public URL (used by /health/tunnel and the Integrations dashboard)
KREUU_PUBLIC_URL=https://kreuu.yourdomain.com

# AI Core
KREUU_MODEL_PROVIDER=claude
ANTHROPIC_API_KEY=sk-ant-...
KREUU_CLAUDE_MODEL=claude-sonnet-5-5

# Messaging platforms (fill whichever you use)
TELEGRAM_BOT_TOKEN=...
TELEGRAM_BOT_USERNAME=KREUUbot
TELEGRAM_WEBHOOK_SECRET=<generate with: openssl rand -hex 24>

SLACK_BOT_TOKEN=xoxb-...
SLACK_SIGNING_SECRET=...
SLACK_BOT_USER_ID=U...

DISCORD_APPLICATION_ID=...
DISCORD_PUBLIC_KEY=...
DISCORD_BOT_TOKEN=...
DISCORD_BOT_USER_ID=...
```

Lock down secret file permissions:
```bash
chmod 600 /opt/kreuu/.env /opt/kreuu/backend/.env
```

---

## Phase 3: Build, Auto-Migrate & Start KREUU

Start the core stack (`db`, `redis`, `api`, `worker`). The `api` container automatically runs `alembic upgrade head` on startup before launching Uvicorn:

```bash
cd /opt/kreuu
docker compose -f docker-compose.prod.yml up -d --build
```

Check container status and logs:

```bash
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml logs -f api worker
```

Verify locally on the server:

```bash
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8000/health/ready
```

`/health/ready` should return **`"status": "ready"`** with **`"postgres": "ok"`**, **`"redis": "ok"`**, and **`"ai_core": "ok"`**!

---

## Phase 4: Put KREUU on a Permanent HTTPS Domain

### Option A: Cloudflare Named Tunnel *(Recommended behind a home/office router — zero open ports!)*

1. Add your domain (e.g., `yourdomain.com`) to a free **Cloudflare** account.
2. Go to **Cloudflare Zero Trust** → **Networks → Tunnels** → **Create a tunnel** → **Cloudflared**.
3. Name it `kreuu-dell` and copy the **Tunnel Token** (`eyJ...`) into `/opt/kreuu/.env` as `CLOUDFLARE_TUNNEL_TOKEN=...`.
4. Under **Public Hostname**, add:
   - **Subdomain:** `kreuu` · **Domain:** `yourdomain.com`
   - **Service Type:** `HTTP` · **URL:** `api:8000`
5. Start the stack with the `tunnel` profile:
   ```bash
   docker compose -f docker-compose.prod.yml --profile tunnel up -d
   ```
6. Open **`https://kreuu.yourdomain.com/app/dashboard.html`** — your permanent HTTPS URL is live and survives server reboots!

### Option B: Caddy Auto-HTTPS *(If your Dell has a public static IP with ports 80 & 443 open)*

1. Point an `A` DNS record for `kreuu.yourdomain.com` to your server's public IP.
2. Open ports 80 and 443: `sudo ufw allow 80,443/tcp`.
3. Set `KREUU_DOMAIN=kreuu.yourdomain.com` in `/opt/kreuu/.env`.
4. Start with the `caddy` profile:
   ```bash
   docker compose -f docker-compose.prod.yml --profile caddy up -d
   ```
   Caddy automatically provisions and renews Let's Encrypt TLS certificates.

---

## Phase 5: Point Telegram, Slack & Discord Permanently at Your Server

Once `https://kreuu.yourdomain.com/health` returns `200 OK`:

- **Telegram** (run once):
  ```bash
  source /opt/kreuu/backend/.env
  curl -X POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/setWebhook" \
    -d "url=https://kreuu.yourdomain.com/webhooks/telegram" \
    -d "secret_token=${TELEGRAM_WEBHOOK_SECRET}"
  ```
- **Slack:** In Slack App Dashboard → **Event Subscriptions → Request URL**, set:
  `https://kreuu.yourdomain.com/webhooks/slack` → **Save Changes**.
- **Discord:** In Discord Developer Portal → **General Information → Interactions Endpoint URL**, set:
  `https://kreuu.yourdomain.com/webhooks/discord` → **Save Changes**.

You can verify everything anytime from **`https://kreuu.yourdomain.com/app/dashboard.html`** by clicking **Check Tunnel** and **Ping /health**.

---

## Phase 6: Daily NVMe Backups & Easy Updates

### Automated Daily PostgreSQL Backups (3:00 AM UTC, 14-day retention)
```bash
chmod +x /opt/kreuu/deploy/backup-db.sh
sudo mkdir -p /var/backups/kreuu && sudo chown "$USER:$USER" /var/backups/kreuu

# Test a backup right now
/opt/kreuu/deploy/backup-db.sh

# Add to crontab
(crontab -l 2>/dev/null; echo "0 3 * * * /opt/kreuu/deploy/backup-db.sh >> /var/log/kreuu-backup.log 2>&1") | crontab -
```

### Deploying Future Code Updates
```bash
cd /opt/kreuu
git pull origin develop
docker compose -f docker-compose.prod.yml --profile tunnel up -d --build
```
*(Migrations run automatically on `api` startup, and `db` / `redis` data stays untouched in Docker volumes.)*
