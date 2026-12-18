#!/bin/bash
# 서버에서 한 번 실행 (deploy.ps1 이 알아서 부름).  ./setup.sh [켤 폴더 ...]
#  - 시간대 Asia/Seoul, python3 확인, systemd 서비스 등록
#  - 인자로 준 폴더(예: live-testnet)는 자동 실행을 켬. 안 주면 등록만.
set -e
APP="$(cd "$(dirname "$0")" && pwd)"
USER_NAME="$(id -un)"

sudo timedatectl set-timezone Asia/Seoul || true
if ! command -v python3 >/dev/null; then
  sudo apt-get update -y && sudo apt-get install -y python3
fi
python3 -c 'import sys; assert sys.version_info >= (3, 8), sys.version' || { echo "python3 3.8 이상이 필요합니다"; exit 1; }

chmod +x "$APP/crs.sh" "$APP/setup.sh"
sed -e "s#__APP__#$APP#g" -e "s#__USER__#$USER_NAME#g" "$APP/server/crs@.service" | sudo tee /etc/systemd/system/crs@.service >/dev/null
sudo systemctl daemon-reload
echo "서비스 등록: crs@<폴더>  (앱 위치 $APP, 사용자 $USER_NAME)"

for d in "$@"; do
  [ -f "$APP/$d/config.json" ] || { echo "✗ $APP/$d/config.json 이 없습니다"; exit 1; }
  [ -f "$APP/$d/state.json" ] || { echo "✗ $d 는 아직 시작 전입니다. 먼저  ./crs.sh $d start  (또는 start --join) 후  ./crs.sh $d on"; exit 1; }
  sudo systemctl enable --now "crs@$d"
  sleep 3
  systemctl --no-pager status "crs@$d" | head -5
done
