"""API 키 암호화 (AES-256-GCM).  서버 API(crs_api.py)와 매매 봇(live_trader.py)이 같이 씀.

마스터 키: <앱>/api/master.key (32바이트, 처음 쓸 때 자동 생성, 권한 600).  CRS_API_HOME 으로 폴더를 바꿀 수 있음.
이 파일을 잃어버리면 저장된 API 키를 풀 수 없으니 사람마다 키를 다시 등록해야 합니다.
막아 주는 것: DB·설정 파일·백업만 새어 나간 경우.  서버 자체를 통째로 뺏기면 막지 못함 (그래서 키에 출금 금지·IP 제한 필수).
"""
import base64
import os
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
API_HOME = Path(os.environ["CRS_API_HOME"]) if os.environ.get("CRS_API_HOME") else APP / "api"
MASTER = API_HOME / "master.key"
_key = [None]


def master_key():
    if _key[0] is None:
        if not MASTER.exists():
            API_HOME.mkdir(parents=True, exist_ok=True)
            tmp = MASTER.with_suffix(".tmp")
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(os.urandom(32))
            os.replace(tmp, MASTER)
        k = MASTER.read_bytes()
        if len(k) != 32:
            raise RuntimeError(f"{MASTER} 가 손상되었습니다")
        _key[0] = k
    return _key[0]


def encrypt(text, aad="crs"):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    n = os.urandom(12)
    ct = AESGCM(master_key()).encrypt(n, text.encode(), aad.encode())
    return "v1:" + base64.b64encode(n + ct).decode()


def decrypt(blob, aad="crs"):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not blob.startswith("v1:"):
        raise ValueError("알 수 없는 암호문 형식")
    raw = base64.b64decode(blob[3:])
    return AESGCM(master_key()).decrypt(raw[:12], raw[12:], aad.encode()).decode()
