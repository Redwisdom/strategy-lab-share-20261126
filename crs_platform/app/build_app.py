"""CRS 매매 앱(APK) 만들기 — 가입·지문 로그인·알림·업데이트만 들어 있는 껍데기 (전략 없음)

실행:  build_app.bat 더블클릭  (또는  python app/build_app.py)
       python app/build_app.py --publish "고친 내용"   만들고 서버에 올림 → 설치된 앱들이 '업데이트' 버튼으로 받음
결과:  프로젝트 폴더의 CRS-v<버전>.apk   (처음 한 번만 이 파일을 사람들에게 보내 설치)

서명 키는 android/keystore.jks (백테스트 앱과 같은 키). 이 키를 잃어버리면 업데이트가 안 되고 모두 앱을 지웠다 다시 깔아야 함.
필요한 것: Android SDK (%LOCALAPPDATA%\\Android\\Sdk), JDK (javac, keytool)
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "android"))
import build_apk as base  # noqa: E402  (SDK 찾기·명령 실행을 그대로 씀)

BUILD = HERE / "build"
KEYSTORE = ROOT / "android" / "keystore.jks"
# 앱 버전: 기능 추가 → 1.2.0, 고치기만 → 1.1.1.  서버에 올릴 때마다 반드시 올려야 함 (같으면 --publish 가 거부)
#   1.0.0  첫 버전 (초대 코드 + 지문)
#   1.1.0  첫 화면: CRS · 아이디·비밀번호·초대 코드, 코드 요청
#   1.1.1  새 아이디 만들 때 비밀번호 두 번 입력·일치 확인
#   1.1.2  업데이트가 갤럭시 '보안 위험 자동 차단'에 막히면 끄는 법 안내
#   1.2.0  일시정지·정리하고 끄기 전에 지문으로 한 번 더 확인
#   1.2.1  로그인 뒤 뒤로가기: 로그인 화면으로 안 돌아가고, 두 번 누르면 종료
# 이제 버전은 server/webapp/changelog.json 맨 위 항목을 씀 (앱 설정의 '업데이트 내역'과 같은 번호)
VERSION = json.loads((Path(__file__).resolve().parent.parent / "server" / "webapp" / "changelog.json").read_text(encoding="utf-8"))[0]["v"]
MIN_SDK, TARGET_SDK = 30, 34   # 안드로이드 11 이상
SERVER = "azureuser@YOUR_SERVER_IP"
SSH_KEY = Path.home() / ".ssh" / "oracle_crs"


def build():
    sdk = base.find_sdk()
    bt = base.newest(sdk / "build-tools", "aapt2.exe" if os.name == "nt" else "aapt2")
    android_jar = base.newest(sdk / "platforms", "android.jar") / "android.jar"
    exe = ".exe" if os.name == "nt" else ""
    aapt2, zipalign = bt / ("aapt2" + exe), bt / ("zipalign" + exe)
    java, javac = base.tool("java"), base.tool("javac")
    if not KEYSTORE.exists():
        base.die("android/keystore.jks 가 없습니다 (백업에서 되살려 주세요. 새로 만들면 이미 깔린 앱이 업데이트되지 않습니다).")
    code = int(time.time() // 60)
    print(f"CRS 매매 앱 v{VERSION} (번호 {code})")
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir()
    print("1/5 리소스 (aapt2)")
    base.run([aapt2, "compile", "--dir", HERE / "res", "-o", BUILD / "res.zip"], "aapt2 compile")
    unsigned = BUILD / "unsigned.apk"
    base.run([aapt2, "link", "-o", unsigned, "-I", android_jar, "--manifest", HERE / "AndroidManifest.xml",
              "-A", HERE / "assets", "--java", BUILD / "gen", BUILD / "res.zip",
              "--min-sdk-version", MIN_SDK, "--target-sdk-version", TARGET_SDK,
              "--version-code", code, "--version-name", VERSION], "aapt2 link")
    print("2/5 자바 컴파일 (javac → d8)")
    sources = list((HERE / "src").rglob("*.java")) + list((BUILD / "gen").rglob("*.java"))
    (BUILD / "classes").mkdir()
    base.run([javac, "--release", "17", "-encoding", "UTF-8", "-XDstringConcat=inline", "-Xlint:-options",
              "-cp", android_jar, "-d", BUILD / "classes"] + sources, "javac")
    (BUILD / "dex").mkdir()
    base.run([java, "-cp", bt / "lib" / "d8.jar", "com.android.tools.r8.D8", "--release", "--lib", android_jar,
              "--min-api", MIN_SDK, "--output", BUILD / "dex"] + list((BUILD / "classes").rglob("*.class")), "d8")
    with zipfile.ZipFile(unsigned, "a", zipfile.ZIP_DEFLATED) as z:
        z.write(BUILD / "dex" / "classes.dex", "classes.dex")
    print("3/5 정렬 (zipalign)")
    aligned = BUILD / "aligned.apk"
    base.run([zipalign, "-f", "-p", "4", unsigned, aligned], "zipalign")
    print("4/5 서명 (apksigner)")
    signed = BUILD / "signed.apk"
    apksigner = [java, "-jar", bt / "lib" / "apksigner.jar"]
    base.run(apksigner + ["sign", "--ks", KEYSTORE, "--ks-pass", "pass:" + base.KS_PASS, "--ks-key-alias", base.KS_ALIAS,
                          "--out", signed, aligned], "apksigner sign")
    print("5/5 확인")
    base.run(apksigner + ["verify", signed], "apksigner verify")
    with zipfile.ZipFile(signed) as z:   # 전략이 들어가지 않았는지
        for n in z.namelist():
            if n.endswith((".html", ".js")) and any(w in z.read(n) for w in (b"PRESETS", b"MACD", b"CRS25", b"macdSig")):
                base.die(f"APK 안의 {n} 에 전략 관련 내용이 있습니다")
    out = ROOT / f"CRS-v{VERSION}.apk"
    shutil.copyfile(signed, out)
    print(f"\n완성: {out}  ({out.stat().st_size / 1024:.0f} KB, 버전 {VERSION} / 번호 {code})")
    return out, code


def published_version():
    """서버에 올라가 있는 버전 이름 (없으면 None)"""
    ssh0 = ["ssh", "-i", str(SSH_KEY), "-o", "ConnectTimeout=20", SERVER]
    out = subprocess.run(ssh0 + ["cat crs/api/releases/latest.json 2>/dev/null || echo {}"], capture_output=True, check=True).stdout
    return json.loads(out.decode("utf-8") or "{}").get("version_name")


def check_version_bumped():
    cur = published_version()
    if cur and [int(x) for x in VERSION.split(".")] <= [int(x) for x in cur.split(".")]:
        base.die(f"서버에 이미 v{cur} 가 있습니다. app/build_app.py 의 VERSION 을 올린 뒤 다시 실행해 주세요 (지금 {VERSION}).")


def publish(apk, code, notes):
    """서버 ~/crs/api/releases 에 올림 → 앱의 '업데이트' 버튼이 이 파일을 받음"""
    data = apk.read_bytes()
    meta = {"version_code": code, "version_name": VERSION, "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data), "notes": notes, "file": f"CRS-{code}.apk", "published": time.strftime("%Y-%m-%d %H:%M")}
    ssh = ["ssh", "-i", str(SSH_KEY), "-o", "ConnectTimeout=20", SERVER]
    rel = "crs/api/releases"
    subprocess.run(ssh + [f"mkdir -p {rel} && cat > {rel}/{meta['file']}.part && mv {rel}/{meta['file']}.part {rel}/{meta['file']}"],
                   input=data, check=True)
    subprocess.run(ssh + [f"cat > {rel}/latest.json.part && mv {rel}/latest.json.part {rel}/latest.json && "
                          f"ls -1t {rel}/CRS-*.apk | tail -n +6 | xargs -r rm -f"],
                   input=json.dumps(meta, ensure_ascii=False).encode(), check=True)
    print(f"서버에 올림: v{VERSION} (번호 {code}). 사람들이 앱을 열면 '업데이트' 안내가 나옵니다.")


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--publish", metavar="고친내용", help="만든 뒤 서버에 올려 앱 업데이트로 배포")
    a = ap.parse_args()
    if a.publish is not None:
        check_version_bumped()   # 만들기 전에 먼저 확인
    apk, code = build()
    if a.publish is not None:
        publish(apk, code, a.publish)


if __name__ == "__main__":
    main()
