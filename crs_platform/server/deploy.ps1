# PC -> Oracle 서버로 올리기.  프로젝트 폴더에서 PowerShell 로:
#   powershell -ExecutionPolicy Bypass -File server\deploy.ps1 -Ip 서버IP                 (파일만 올리고 서비스 등록, 아직 안 켬)
#   powershell -ExecutionPolicy Bypass -File server\deploy.ps1 -Ip 서버IP -Start          (올리고 서버에서 자동 실행 켬)
#   -Folder live   : 실전 폴더를 올릴 때 (기본은 live-testnet = 데모)
# -Start 는 PC 에서 같은 폴더가 돌고 있으면 거부함 (두 곳에서 같이 돌면 주문이 두 번 나감)
param(
    [Parameter(Mandatory = $true)][string]$Ip,
    [string]$Folder = "live-testnet",
    [string]$Key = "$HOME\.ssh\oracle_crs",
    [string]$User = "ubuntu",
    [switch]$Start,
    [switch]$ReplaceState   # 서버에 이미 있는 state.json 도 PC 것으로 덮어씀 (보통은 쓰지 않음)
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Remote = "$User@$Ip"
$App = "crs"
$Opt = @("-i", $Key, "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=15")

function Invoke-Remote([string]$cmd) {
    & ssh @Opt $Remote $cmd
    if ($LASTEXITCODE -ne 0) { throw "서버 명령 실패: $cmd" }
}
function Send-Files([string]$dest, [string[]]$files) {
    # scp 는 "D:\..." 의 콜론을 서버 이름으로 읽으므로 상대 경로·슬래시로
    $rel = $files | ForEach-Object { $_ -replace '\\', '/' }
    & scp @Opt -q $rel "${Remote}:$App/$dest"
    if ($LASTEXITCODE -ne 0) { throw "올리기 실패: $files" }
}

if (-not (Test-Path $Key)) { throw "SSH 키가 없습니다: $Key" }
if (-not (Test-Path "$Folder\config.json")) { throw "$Folder\config.json 이 없습니다" }

# PC 에서 같은 폴더가 돌고 있는지
$pcRunning = $false
if (Test-Path "$Folder\runner.pid") {
    $procId = [int](Get-Content "$Folder\runner.pid" -Raw).Trim()
    $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($p -and $p.ProcessName -like "python*") { $pcRunning = $true }
}
if ($Start -and $pcRunning) {
    throw "PC 에서 $Folder 가 아직 돌고 있습니다 (PID $procId). 그 PowerShell 창을 닫은 뒤 다시 실행해 주세요."
}

Write-Host "1/4 서버 연결 확인 ($Remote)"
Invoke-Remote "mkdir -p $App/tools $App/data $App/paper $App/server $App/$Folder"
$active = (& ssh @Opt $Remote "systemctl is-active crs@$Folder 2>/dev/null || true").Trim()
if ($active -eq "active") {
    throw "서버에서 crs@$Folder 가 이미 돌고 있습니다. 서버에서 ./crs.sh $Folder off 로 끈 뒤 다시 실행해 주세요 (상태 파일을 덮어쓰지 않게)."
}

Write-Host "2/4 프로그램·시세 파일 올리기"
Send-Files "tools/" @("tools\paper_trader.py", "tools\live_trader.py")
Send-Files "data/" (Get-ChildItem "data\binance-*.js" | ForEach-Object { "data/" + $_.Name })
if (Test-Path "paper\telegram.json") { Send-Files "paper/" @("paper\telegram.json") }
Send-Files "server/" @("server\crs@.service")
Send-Files "" @("server\setup.sh", "server\crs.sh")

Write-Host "3/4 설정·상태 올리기 ($Folder)"
$files = @("$Folder\config.json")
$serverHasState = (& ssh @Opt $Remote "test -f $App/$Folder/state.json && echo yes || echo no").Trim() -eq "yes"
if ($pcRunning) {
    # PC 가 아직 돌고 있으면 상태가 계속 바뀌므로 올리지 않음 (미리 올린 옛 사본이 -Start 때 남아 버리는 걸 막음)
    Write-Host "   PC 에서 아직 돌고 있어 상태 파일은 올리지 않습니다 (-Start 때 올림)"
} elseif ($serverHasState -and -not $ReplaceState) {
    Write-Host "   서버에 이미 상태 파일이 있어 그대로 둡니다 (PC 것으로 덮으려면 -ReplaceState)"
} else {
    if (Test-Path "$Folder\state.json") { $files += "$Folder\state.json" }
    if (Test-Path "$Folder\log.txt") { $files += "$Folder\log.txt" }
}
Send-Files "$Folder/" $files
Invoke-Remote "chmod 600 $App/$Folder/config.json $App/paper/telegram.json 2>/dev/null; sed -i 's/\r$//' $App/setup.sh $App/crs.sh $App/server/crs@.service; chmod +x $App/setup.sh $App/crs.sh"

Write-Host "4/4 서버 설정"
if ($Start) { Invoke-Remote "cd $App && ./setup.sh $Folder" } else { Invoke-Remote "cd $App && ./setup.sh" }

Write-Host ""
if ($Start) {
    Write-Host "완료: 서버에서 $Folder 자동 실행을 켰습니다. 이제 PC 창은 다시 켜지 마세요."
} else {
    Write-Host "완료: 파일만 올렸습니다. 점검:  ssh -i $Key $Remote `"cd $App && ./crs.sh $Folder check`""
}
