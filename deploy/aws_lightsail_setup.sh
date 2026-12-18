#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# AWS Lightsail (Ubuntu 24.04) One-Command Setup for Bithumb S2 Trading Bot
# Designed so additional bots (stock-bot, scalp-bot) can share the same server.
# ==============================================================================

APP_DIR="${APP_DIR:-$HOME/binance-strategy-lab}"
SERVICE_NAME="bithumb-s2-bot"

echo "[1/6] Installing system packages (python3-venv, git, sqlite3)..."
sudo apt-get update -qq
sudo apt-get install -y -qq python3-venv python3-pip git sqlite3

echo "[2/6] Setting timezone to Asia/Seoul (KST)..."
sudo timedatectl set-timezone Asia/Seoul || true

echo "[3/6] Creating Python virtual environment & installing dependencies..."
cd "$APP_DIR"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip -q
.venv/bin/pip install -e . -q

echo "[4/6] Preparing .env and runtime directories..."
mkdir -p "$APP_DIR/bot_data/backups" "$APP_DIR/logs"
if [ ! -f "$APP_DIR/bots/bithumb_s2/.env" ]; then
    cp "$APP_DIR/bots/bithumb_s2/.env.example" "$APP_DIR/bots/bithumb_s2/.env"
    chmod 600 "$APP_DIR/bots/bithumb_s2/.env"
    echo " -> Created bots/bithumb_s2/.env (edit this file with your Telegram/Bithumb keys)"
else
    echo " -> Existing bots/bithumb_s2/.env preserved."
fi

echo "[5/6] Installing systemd service (${SERVICE_NAME})..."
CURRENT_USER="$(whoami)"
sed -e "s|User=ubuntu|User=${CURRENT_USER}|g" \
    -e "s|/home/ubuntu/binance-strategy-lab|${APP_DIR}|g" \
    "$APP_DIR/deploy/bithumb-s2-bot.service" | sudo tee "/etc/systemd/system/${SERVICE_NAME}.service" >/dev/null

sudo systemctl daemon-reload
sudo systemctl enable "${SERVICE_NAME}"

echo "[6/6] Adding daily SQLite backup cron job (09:10 KST)..."
BACKUP_CMD="10 9 * * * [ -f ${APP_DIR}/bot_data/bithumb_s2.db ] && sqlite3 ${APP_DIR}/bot_data/bithumb_s2.db \".backup '${APP_DIR}/bot_data/backups/bithumb_s2_\$(date +\\%Y\\%m\\%d).db'\" && find ${APP_DIR}/bot_data/backups -name '*.db' -mtime +60 -delete"
( crontab -l 2>/dev/null | grep -v "bithumb_s2.db" || true; echo "$BACKUP_CMD" ) | crontab -

echo ""
echo "=================================================================="
echo " Setup Complete!"
echo " Next steps:"
echo "   1. Edit secrets:   nano ${APP_DIR}/bots/bithumb_s2/.env"
echo "   2. Test Telegram:  ${APP_DIR}/.venv/bin/python -m bots.bithumb_s2 --test-telegram"
echo "   3. Check signals:  ${APP_DIR}/.venv/bin/python -m bots.bithumb_s2 --check-signal"
echo "   4. Start 24/7 bot: sudo systemctl start ${SERVICE_NAME}"
echo "   5. View logs:      journalctl -u ${SERVICE_NAME} -f"
echo "=================================================================="
