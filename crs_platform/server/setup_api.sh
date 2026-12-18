#!/bin/bash
# 서버에서 한 번 실행:  ./setup_api.sh <도메인>     예) ./setup_api.sh mycrs.duckdns.org
#  - Caddy(HTTPS, 무료 인증서 자동) 설치·설정, crs-api 서비스 등록·시작
#  - 알림·승인용 텔레그램은 처음이면 paper/telegram.json 의 봇·채팅을 그대로 씀
#  - Azure 네트워크 보안 그룹에서 80·443 포트(TCP)를 먼저 열어 두어야 인증서를 받을 수 있음
set -e
APP="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="$(id -un)"
DOMAIN="$1"
[ -n "$DOMAIN" ] || { echo "사용법: ./setup_api.sh <도메인>"; exit 1; }
[[ "$DOMAIN" =~ ^[a-z0-9.-]+$ ]] || { echo "도메인 형식이 이상합니다: $DOMAIN"; exit 1; }

python3 -c 'import cryptography' 2>/dev/null || { sudo apt-get update -y && sudo apt-get install -y python3-cryptography; }
command -v caddy >/dev/null || { sudo apt-get update -y && sudo apt-get install -y caddy; }

mkdir -p "$APP/api" && chmod 700 "$APP/api"
if [ ! -f "$APP/api/telegram.json" ] && [ -f "$APP/paper/telegram.json" ]; then
  python3 "$APP/tools/crs_api.py" telegram --from-paper
fi

sed -e "s#__APP__#$APP#g" -e "s#__USER__#$USER_NAME#g" "$APP/server/crs-api.service" | sudo tee /etc/systemd/system/crs-api.service >/dev/null
sed -e "s#__DOMAIN__#$DOMAIN#g" "$APP/server/Caddyfile" | sudo tee /etc/caddy/Caddyfile >/dev/null
sudo caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now crs-api
sudo systemctl restart crs-api
sudo systemctl enable caddy
sudo systemctl reload caddy || sudo systemctl restart caddy
echo "$DOMAIN" > "$APP/api/domain"
sleep 3
systemctl --no-pager status crs-api | head -4
echo "확인: curl https://$DOMAIN/api/ping   (인증서 받는 데 1분쯤 걸릴 수 있음)"
