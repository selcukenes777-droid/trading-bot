#!/usr/bin/env bash
# One-time server setup for a fresh Ubuntu 24.04 server. Run as root from the repo folder:
#   bash deploy/setup.sh
# Safe to run again: it never overwrites an existing .env or config.yaml.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> Installing Docker, firewall and updates"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q docker.io docker-compose-v2 ufw unattended-upgrades curl
systemctl enable --now docker

echo "==> Firewall: allow only SSH, HTTP and HTTPS"
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

if ! swapon --show | grep -q .; then
  echo "==> Adding 1 GB swap (helps on small servers)"
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# The server's public IPv4 (DigitalOcean metadata first, then the local interface).
IP=$(curl -s -m 3 http://169.254.169.254/metadata/v1/interfaces/public/0/ipv4/address || true)
if [ -z "$IP" ]; then IP=$(hostname -I | tr ' ' '\n' | grep -E '^[0-9]+\.' | grep -vE '^(10|127|172\.(1[6-9]|2[0-9]|3[01])|192\.168)\.' | head -1); fi

if [ ! -f config.yaml ]; then
  echo "==> Creating config.yaml (paper trading, approvals in the app)"
  cp config.example.yaml config.yaml
  sed -i 's/^  method: telegram .*/  method: app          # telegram | app | console | none/' config.yaml
fi

if [ ! -f .env ]; then
  echo "==> Creating .env with a new app password"
  cp .env.example .env
  TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(24))")
  sed -i "s|^TRADEBOT_APP_TOKEN=.*|TRADEBOT_APP_TOKEN=${TOKEN}|" .env
  echo "" >> .env
  echo "# Web address for the app (free HTTPS via sslip.io, points at this server's IP)" >> .env
  echo "DOMAIN=${IP//./-}.sslip.io" >> .env
fi
chmod 600 .env

echo "==> Building and starting the bot (takes a few minutes the first time)"
docker compose up -d --build

DOMAIN=$(grep '^DOMAIN=' .env | cut -d= -f2)
TOKEN=$(grep '^TRADEBOT_APP_TOKEN=' .env | cut -d= -f2)
cat <<MSG

==================================================================
 Done. The bot is running in PAPER mode (fake money).

 App:       https://${DOMAIN}
 Password:  ${TOKEN}
            (save it in your password manager; it is also in .env)

 Server IP to allowlist on your Coinbase API key:  ${IP}
==================================================================
MSG
