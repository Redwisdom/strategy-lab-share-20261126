"""갤럭시(안드로이드) 앱 만들기 — index.html 과 data/ 를 통째로 넣은 APK 를 만든다.

실행: 프로젝트 폴더의 "build_apk.bat" 더블클릭 (또는  python android/build_apk.py)
결과: 프로젝트 폴더의 공정의뢰서-v<버전>.apk (예: 공정의뢰서-v0.1.0.apk)  → 폰으로 옮겨서 설치 (같은 이름의 앱이 있으면 그 위에 업데이트됨)

앱에 들어가는 것
  index.html        그대로 (차트 라이브러리 주소만 앱 안의 파일로 바꿈 → 앱은 CDN 없이 켜진다)
  data/*.js         저장해 둔 4시간봉. 그 뒤의 봉은 앱을 열 때 거래소에서 받는다 (PC 페이지와 같음)
  가상매매 제어판    넣지 않는다. PC 의 가상매매 서버는 이 PC 에서만 접속되기 때문 (진행 상황은 텔레그램으로)
index.html 이나 data/ 를 바꾼 뒤에는 이 스크립트를 다시 돌려 새 APK 를 폰에 설치하면 된다.

필요한 것 (이미 설치됨)
  Android SDK  %LOCALAPPDATA%\\Android\\Sdk  (platforms, build-tools)   다른 곳이면 환경 변수 ANDROID_HOME
  JDK          javac, keytool 이 PATH 에 있어야 함
android/keystore.jks 는 앱 서명 키다. 지우면 새로 만들어지지만, 그러면 폰에서 예전 앱을 지워야 새 APK 가 설치된다.
"""
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = HERE / "build"
VENDOR = HERE / "vendor"
KEYSTORE = HERE / "keystore.jks"
KS_PASS = "android"          # 이 PC 에서만 쓰는 자체 서명 키 (안드로이드 디버그 키와 같은 관례)
KS_ALIAS = "app"
# 앱 버전 (폰의 설정 → 애플리케이션 → 공정의뢰서, 앱 화면 맨 위 제목 옆에 보임). 바꿀 때 여기만 고친다.
#   정식 전에는 0.x.y : 기능 추가 → 0.2.0, 고치기만 → 0.1.1
VERSION = "0.1.0"
OUT_NAME = f"공정의뢰서-v{VERSION}.apk"   # 결과 파일 이름에 버전을 붙인다
MIN_SDK, TARGET_SDK = 26, 34   # 안드로이드 8.0 이상 · 대상 34 (시스템 표시줄 아래로 화면이 깔리지 않게)
CDN_RE = re.compile(r'https://cdn\.jsdelivr\.net/npm/lightweight-charts@([\d.]+)/dist/(lightweight-charts\.standalone\.production\.js)')


def die(msg):
    sys.exit("오류: " + msg)


def run(cmd, what):
    """명령을 실행하고, 실패하면 출력과 함께 멈춘다."""
    r = subprocess.run([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = r.stdout.decode("utf-8", errors="replace").strip()
    if r.returncode != 0:
        die(f"{what} 실패\n{out}")
    return out


def ver_key(name):
    return [int(x) for x in re.findall(r"\d+", name)]


def find_sdk():
    cands = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"),
             str(Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk")]
    for c in cands:
        if c and (Path(c) / "build-tools").is_dir() and (Path(c) / "platforms").is_dir():
            return Path(c)
    die("Android SDK 를 찾지 못했습니다 (%LOCALAPPDATA%\\Android\\Sdk 또는 환경 변수 ANDROID_HOME).")


def newest(folder, need):
    """folder 아래에서 need 파일이 있는 가장 높은 버전 폴더 (rc 등 미리보기 버전은 뺀다)."""
    dirs = [d for d in folder.iterdir() if (d / need).exists() and not re.search(r"rc|beta|canary|ext", d.name, re.I)]
    if not dirs:
        die(f"{folder} 에 쓸 수 있는 버전이 없습니다 ({need}).")
    return max(dirs, key=lambda d: ver_key(d.name))


def tool(name):
    p = shutil.which(name)
    if not p and os.environ.get("JAVA_HOME"):
        p = shutil.which(name, path=str(Path(os.environ["JAVA_HOME"]) / "bin"))
    if not p:
        die(f"{name} 을(를) 찾지 못했습니다. JDK 가 설치되어 PATH 에 있어야 합니다.")
    return p


def stage_assets():
    """앱에 넣을 파일을 build/assets 에 모은다."""
    assets = BUILD / "assets"
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    m = CDN_RE.search(html)
    if not m:
        die("index.html 에서 차트 라이브러리(lightweight-charts) 주소를 찾지 못했습니다.")
    url, version, fname = m.group(0), m.group(1), m.group(2)
    lib = VENDOR / f"lightweight-charts-{version}.js"
    if not lib.exists():   # 페이지가 쓰는 것과 같은 파일을 한 번만 받아 둔다
        print(f"  차트 라이브러리 {version} 받는 중…")
        VENDOR.mkdir(exist_ok=True)
        with urllib.request.urlopen(url, timeout=60) as res:
            body = res.read()
        if b"LightweightCharts" not in body:
            die("받은 차트 라이브러리 파일이 이상합니다: " + url)
        lib.write_bytes(body)
    (assets / "lib").mkdir(parents=True)
    (assets / "data").mkdir()
    shutil.copyfile(lib, assets / "lib" / fname)
    ver_tag = 'id="appVer"></span>'
    if ver_tag not in html:
        die("index.html 에서 앱 버전 자리(id=\"appVer\")를 찾지 못했습니다.")
    html = html.replace(url, "lib/" + fname).replace(ver_tag, f'id="appVer">v{VERSION}</span>')
    (assets / "index.html").write_text(html, encoding="utf-8")
    files = sorted((ROOT / "data").glob("*.js"))
    if not files:
        die("data/ 폴더에 시세 파일(*.js)이 없습니다.")
    for f in files:
        shutil.copyfile(f, assets / "data" / f.name)
    return assets, len(files)


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    sdk = find_sdk()
    bt = newest(sdk / "build-tools", "aapt2.exe" if os.name == "nt" else "aapt2")
    android_jar = newest(sdk / "platforms", "android.jar") / "android.jar"
    exe = ".exe" if os.name == "nt" else ""
    aapt2, zipalign = bt / ("aapt2" + exe), bt / ("zipalign" + exe)
    java, javac, keytool = tool("java"), tool("javac"), tool("keytool")
    print(f"공정의뢰서 앱 v{VERSION}")
    print(f"SDK: {sdk}  (build-tools {bt.name}, {android_jar.parent.name})")

    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir()

    print("1/6 앱에 넣을 파일 모으기")
    assets, n = stage_assets()
    print(f"  index.html + 시세 파일 {n}개")

    print("2/6 리소스 묶기 (aapt2)")
    run([aapt2, "compile", "--dir", HERE / "res", "-o", BUILD / "res.zip"], "aapt2 compile")
    unsigned = BUILD / "unsigned.apk"
    now = time.time()
    run([aapt2, "link", "-o", unsigned, "-I", android_jar, "--manifest", HERE / "AndroidManifest.xml",
         "-A", assets, "--java", BUILD / "gen", BUILD / "res.zip",
         "--min-sdk-version", MIN_SDK, "--target-sdk-version", TARGET_SDK,
         "--version-code", int(now // 60),   # 빌드 번호: 새로 만들 때마다 커진다 → 폰에서 그대로 업데이트됨
         "--version-name", VERSION], "aapt2 link")

    print("3/6 자바 컴파일 (javac → d8)")
    sources = list((HERE / "src").rglob("*.java")) + list((BUILD / "gen").rglob("*.java"))
    (BUILD / "classes").mkdir()
    run([javac, "--release", "17", "-encoding", "UTF-8", "-XDstringConcat=inline", "-Xlint:-options",
         "-cp", android_jar, "-d", BUILD / "classes"] + sources, "javac")
    (BUILD / "dex").mkdir()
    run([java, "-cp", bt / "lib" / "d8.jar", "com.android.tools.r8.D8", "--lib", android_jar, "--min-api", MIN_SDK,
         "--output", BUILD / "dex"] + list((BUILD / "classes").rglob("*.class")), "d8")
    with zipfile.ZipFile(unsigned, "a", zipfile.ZIP_DEFLATED) as z:
        z.write(BUILD / "dex" / "classes.dex", "classes.dex")

    print("4/6 정렬 (zipalign)")
    aligned = BUILD / "aligned.apk"
    run([zipalign, "-f", "-p", "4", unsigned, aligned], "zipalign")

    print("5/6 서명 (apksigner)")
    if not KEYSTORE.exists():
        print("  서명 키를 새로 만듭니다: android/keystore.jks")
        run([keytool, "-genkeypair", "-keystore", KEYSTORE, "-storetype", "PKCS12", "-storepass", KS_PASS, "-alias", KS_ALIAS,
             "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000", "-dname", "CN=local app"], "keytool")
    signed = BUILD / "signed.apk"
    apksigner = [java, "-jar", bt / "lib" / "apksigner.jar"]
    run(apksigner + ["sign", "--ks", KEYSTORE, "--ks-pass", "pass:" + KS_PASS, "--ks-key-alias", KS_ALIAS,
                     "--out", signed, aligned], "apksigner sign")

    print("6/6 확인")
    run(apksigner + ["verify", signed], "apksigner verify")
    run([zipalign, "-c", "-p", "4", signed], "zipalign 확인")
    out = ROOT / OUT_NAME
    shutil.copyfile(signed, out)
    print(f"\n완성: {out}  (버전 {VERSION}, {out.stat().st_size / 1024 / 1024:.1f} MB)")
    print("이 파일을 폰으로 옮겨서(카카오톡 나에게 보내기·USB·구글 드라이브 등) 눌러 설치하세요.")


if __name__ == "__main__":
    main()
