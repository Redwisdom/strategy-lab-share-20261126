# 서버로 옮기기 (지금: Azure 12개월 무료 · Oracle 은 나중에 되면 옮김)

## Z. Microsoft Azure 로 서버 만들기 (지금 쓰는 방법)
1. https://azure.microsoft.com/ko-kr/free 에서 무료 계정 (카드 본인 확인).
2. 포털 → **Virtual machines → Create → Azure virtual machine**
   - 리소스 그룹: 새로 `crs` · 이름: `crs-vm` · 지역 **Korea Central**
   - 이미지: **Ubuntu Server (최신 LTS) - x64 Gen2** ("Free services eligible" 표시 확인)
   - 크기: **Standard_B1s** ("Free services eligible" 표시 확인 — 다른 크기는 요금이 나옴)
   - 인증: **SSH public key** · 사용자 이름 `azureuser` · 키: **Use existing public key** → `C:\Users\YOUR_USER\.ssh\crs_key.pub` 내용 붙여 넣기
   - 인바운드 포트: **SSH (22)** 만
   - 디스크: OS 디스크 **Premium SSD**, 크기 **64GB (P6)** (무료 범위), "Delete with VM" 체크
   - 네트워킹: 공용 IP 새로 만들기(Static), "Delete public IP and NIC when VM is deleted" 체크
3. **Review + create** → 요금 표시가 무료 범위인지 확인 → Create.
4. 만들어지면 VM 화면의 **Public IP address** 를 아래 D 의 `서버IP` 로, 사용자는 `-User azureuser` 를 붙여서 씁니다.
5. (권장) **Cost Management → Budgets** 에서 월 1달러 예산 알림을 걸어, 실수로 요금이 생기면 메일이 오게 합니다.

---

## L. AWS Lightsail 로 서버 만들기 (지금 쓰는 방법)
1. https://lightsail.aws.amazon.com 에서 AWS 계정 만들기 (영문 이름·주소, 해외 결제 되는 카드).
2. **Create instance** → 지역 **Tokyo (ap-northeast-1)** · 플랫폼 **Linux/Unix** · 블루프린트 **OS Only → Ubuntu** (최신 LTS).
3. **SSH key pair** → **Change SSH key pair** → **Upload New** → `C:\Users\YOUR_USER\.ssh\crs_key.pub` (이름은 oracle 이지만 그대로 씀).
4. 요금제: **IPv4 가 포함된** 가장 싼 요금제 (IPv6 전용 요금제는 고르지 않음 — 바이낸스 API 접속 문제).
5. 인스턴스 이름은 아무거나 → **Create instance**.
6. **Networking → Create static IP** → 이 인스턴스에 붙이기 (붙여 둔 동안은 추가 요금 없음). 이 고정 IP 를 아래 D 의 `서버IP` 로 씁니다.
7. 사용자 이름은 `ubuntu` 라서 아래 D 부터 그대로 하면 됩니다.

---
(아래 A~C 는 Oracle 용, 참고로 남겨 둠)

PC 를 꺼 두어도 서버에서 24시간 자동매매가 돌게 하는 순서입니다.
서버 쪽 프로그램·설치 스크립트·SSH 키는 이미 준비돼 있습니다. **A ~ C 는 직접 하셔야 하고, D 부터는 명령 한 줄입니다.**

| 준비된 것 | 위치 |
|---|---|
| SSH 키 (서버 접속용) | `C:\Users\YOUR_USER\.ssh\crs_key` (비밀 키, 남에게 주지 않음) · `oracle_crs.pub` (서버에 올리는 공개 키) |
| PC → 서버 올리기 | `server\deploy.ps1` |
| 서버 설치 (자동 실행 등록) | `server\setup.sh` · `server\crs@.service` |
| 서버 단축 명령 | `server\crs.sh` |

---

## A. Oracle Cloud 가입
1. https://www.oracle.com/kr/cloud/free/ → **무료로 시작하기**.
2. **홈 지역(Home Region)은 `Japan East (Tokyo)`** 로 고릅니다. 나중에 바꿀 수 없습니다. (가입 화면에 한국 지역이 없었음 · 바이낸스 서버와 가까운 도쿄가 가장 적합)
3. 신용카드 본인 확인이 있습니다 (소액 승인 후 취소, 무료 범위에서는 청구되지 않음).

## B. (권장) 종량제(Pay As You Go)로 전환
- 무료 계정은 CPU 를 거의 안 쓰는 서버를 Oracle 이 **회수(삭제)할 수 있습니다**. 이 자동매매는 4시간에 한 번만 일해서 해당될 수 있습니다.
- 종량제로 바꿔도 **Always Free 범위 안의 자원은 계속 무료**이고, 회수 대상에서 빠집니다.
- 메뉴: 오른쪽 위 프로필 → **Billing / Upgrade and Manage Payment** → Pay As You Go.
- 이후에는 서버를 만들 때 **"Always Free-eligible"** 표시가 있는 것만 고르세요 (그 밖의 것은 요금이 나옴).

## C. 서버 만들기
1. 메뉴 **Compute → Instances → Create instance**.
2. **Image**: `Canonical Ubuntu` (24.04 등 최신 LTS).
3. **Shape**: `VM.Standard.E2.1.Micro` (AMD, Always Free) — 이 프로그램에는 충분합니다.
   `VM.Standard.A1.Flex` (Ampere, 1 OCPU · 6GB) 도 무료인데 서울은 자리가 없다는 오류가 자주 납니다.
4. **Networking**: 기본값 그대로, **Assign a public IPv4 address** 가 켜져 있는지 확인.
5. **Add SSH keys**: **Upload public key files (.pub)** → `C:\Users\YOUR_USER\.ssh\crs_key.pub` 선택.
6. **Create**. 1~2분 뒤 상태가 **Running** 이 되면 화면의 **Public IP address** 를 복사합니다.

> 서버를 **Terminate(삭제)** 하지 않는 한 IP 가 유지됩니다. 실전 키에 이 IP 로 제한을 걸 것이므로, IP 가 바뀌지 않게 하려면
> Networking → **Reserved public IPs** 로 고정 IP 를 만들어 붙여 두면 더 안전합니다.

## D. 접속 확인 (PC PowerShell)
```powershell
ssh -i $HOME\.ssh\oracle_crs ubuntu@서버IP "uname -a; python3 --version"
```
처음 한 번 `yes` 를 묻으면 `yes`. 리눅스 정보와 Python 버전이 나오면 성공입니다.

## E. 데모 매매를 서버로 옮기기
1. PC 에서 `run` 이 돌고 있는 **PowerShell 창을 닫습니다** (두 곳에서 같이 돌면 주문이 두 번 나감 — 스크립트가 이것을 확인하고 막습니다).
2. 프로젝트 폴더에서:
```powershell
powershell -ExecutionPolicy Bypass -File server\deploy.ps1 -Ip 서버IP -Start
```
→ 프로그램·시세·텔레그램 설정·데모 설정과 **지금 상태(state.json)** 를 올리고, 서버에서 자동 실행을 켭니다. 이어서 그대로 이어 갑니다.
서버를 재부팅해도 자동으로 다시 켜지고, 오류로 꺼지면 30초 뒤 다시 켜집니다.

## F. 서버에서 쓰는 명령
접속: `ssh -i $HOME\.ssh\oracle_crs ubuntu@서버IP` 후 `cd crs`
```
./crs.sh live-testnet status     현재 상황 (텔레그램으로)
./crs.sh live-testnet log        최근 로그
./crs.sh live-testnet state      자동 실행이 켜져 있는지
./crs.sh live-testnet off | on   자동 실행 끄기 / 켜기
./crs.sh live-testnet pause --all     새 주문 멈춤
./crs.sh live-testnet flatten --all --yes   포지션 모두 정리
```
PC 에서 한 줄로: `ssh -i $HOME\.ssh\oracle_crs ubuntu@서버IP "cd crs && ./crs.sh live-testnet log"`

## G. 나중에 실전으로 갈 때
1. 바이낸스 실제 계정 → 서브 계정마다 API 키 (현물·선물 거래만, 출금 끔, **IP 제한 = 서버 IP**).
2. PC 의 `live\config.json` 에 키를 넣고 (처음엔 `"dry_run": true` 그대로).
3. 올리기 (아직 켜지 않음):
```powershell
powershell -ExecutionPolicy Bypass -File server\deploy.ps1 -Ip 서버IP -Folder live
```
4. 서버에서 `./crs.sh live check` → `./crs.sh live start` → `./crs.sh live on`.
   dry_run 알림을 확인한 뒤 서버의 `~/crs/live/config.json` 에서 `"dry_run": false` 로 바꾸고 `./crs.sh live off` → `on`.

## 프로그램을 고쳤을 때 다시 올리기
서버에서 `./crs.sh <폴더> off` → PC 에서 `deploy.ps1 -Ip 서버IP -Folder <폴더>` (`-Start` 를 붙이면 다시 켬).
서버에 이미 있는 state.json(지금 포지션 기록)은 덮어쓰지 않습니다. PC 것으로 바꿔야 할 때만 `-ReplaceState` 를 붙입니다.
서버 상태를 PC 로 받아 보려면: `scp -i $HOME\.ssh\oracle_crs ubuntu@서버IP:crs/<폴더>/state.json <폴더>\`
