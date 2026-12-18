#!/bin/bash
# 서버에서 쓰는 단축 명령.  사용법:  ./crs.sh <폴더> <명령>
#   ./crs.sh live-testnet status      현재 상황 (텔레그램)
#   ./crs.sh live-testnet check       키·잔고 점검
#   ./crs.sh live-testnet log         최근 로그
#   ./crs.sh live-testnet on|off      자동 실행 켜기/끄기 (서버 재부팅해도 유지)
#   ./crs.sh live-testnet state       자동 실행 상태
#   그 밖의 명령은 live_trader.py 로 그대로 넘김 (pause --all, flatten --all --yes 등)
set -e
APP="$(cd "$(dirname "$0")" && pwd)"
DIR="$1"; shift || true
if [ -z "$DIR" ] || [ ! -d "$APP/$DIR" ]; then
  echo "사용법: ./crs.sh <폴더> <명령>   (폴더: $(cd "$APP" && ls -d live* 2>/dev/null | tr '\n' ' '))"; exit 1
fi
case "$1" in
  log)   tail -n "${2:-40}" "$APP/$DIR/log.txt" ;;
  on)    [ -f "$APP/$DIR/state.json" ] || { echo "아직 시작 전입니다. 먼저 ./crs.sh $DIR start"; exit 1; }
         sudo systemctl enable --now "crs@$DIR"; systemctl --no-pager status "crs@$DIR" | head -5 ;;
  off)   sudo systemctl disable --now "crs@$DIR"; echo "꺼짐: crs@$DIR" ;;
  state) systemctl --no-pager status "crs@$DIR" | head -12 ;;
  *)     cd "$APP" && LIVE_HOME="$APP/$DIR" python3 tools/live_trader.py "$@" ;;
esac
