"""풀 자동 로그인. 캡차 솔버 없으면 import-cookie 경로를 써라."""
import base64
import json
import time
from typing import Callable

import requests

from . import config

Solver = Callable[[str, str, dict], str]

WEB_LOGIN_KEY = "476068BF-9607-4799-B53D-966BE98E2B81"


def fetch_public_key(action: str = "ACTION_TYPE_WEB_LOGIN") -> str:
    try:
        meta = requests.get(f"{config.CDN}/captcha/v1/metadata", timeout=15).json()
        return meta["funCaptchaPublicKeys"][action]
    except Exception:
        return WEB_LOGIN_KEY


def _fresh() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": config.UA,
                      "Origin": "https://www.roblox.com",
                      "Referer": "https://www.roblox.com/login"})
    s.get("https://www.roblox.com/home", timeout=20)
    return s


def _csrf(s: requests.Session, url: str) -> str:
    r = s.post(url, json={}, timeout=20)
    return r.headers.get("x-csrf-token", "")


def login(username: str, password: str, solver: Solver | None = None,
          twofa: str | None = None) -> str:
    s = _fresh()
    url = f"{config.AUTH}/v2/login"
    csrf = _csrf(s, url)
    body = {"ctype": "Username", "cvalue": username, "password": password}
    r = s.post(url, json=body, headers={"X-CSRF-TOKEN": csrf}, timeout=25)

    if r.status_code == 403 and "rblx-challenge-id" in r.headers:
        if solver is None:
            raise RuntimeError("캡차 챌린지 발생 — 솔버 없이는 불가")
        cid = r.headers["rblx-challenge-id"]
        meta = json.loads(base64.b64decode(r.headers["rblx-challenge-metadata"]))
        token = solver(fetch_public_key(), meta.get("dataExchangeBlob", ""), meta)

        cm = {"unifiedCaptchaId": meta.get("unifiedCaptchaId"),
              "captchaToken": token, "actionType": "Login"}
        s.post(f"{config.APIS}/challenge/v1/continue",
               json={"challengeId": cid, "challengeType": "captcha",
                     "challengeMetadata": json.dumps(cm)}, timeout=30)

        body.update({"captchaToken": token,
                     "captchaProvider": "PROVIDER_ARKOSE_LABS",
                     "captchaId": cm["unifiedCaptchaId"]})
        r = s.post(url, json=body, headers={
            "X-CSRF-TOKEN": csrf,
            "Rblx-Challenge-Id": cid,
            "Rblx-Challenge-Type": "captcha",
            "Rblx-Challenge-Metadata": base64.b64encode(
                json.dumps(cm).encode()).decode()}, timeout=25)

    data = r.json() if r.text.startswith("{") else {}
    challenge = data.get("challenge") or {}
    if challenge.get("type") == "twostepverification":
        if not twofa:
            raise RuntimeError("2FA 필요 — 코드를 입력해라")
        vr = s.post(f"{config.AUTH}/v1/twostepverification/verify", json={
            "actionType": "Login", "code": twofa,
            "challengeId": challenge["metadata"]["challengeId"]}, timeout=25)
        if vr.status_code != 200:
            raise RuntimeError(f"2FA 실패 {vr.status_code} {vr.text[:200]}")

    for c in s.cookies:
        if c.name == ".ROBLOSECURITY":
            return c.value
    raise RuntimeError(f"로그인 실패: {r.status_code} {r.text[:300]}")


def anticaptcha_solver(api_key: str) -> Solver:
    def _solve(public_key: str, blob: str, _ctx: dict) -> str:
        base = "https://api.anti-captcha.com"
        task = requests.post(f"{base}/createTask", json={
            "clientKey": api_key,
            "task": {"type": "FunCaptchaTaskProxyless",
                     "websiteURL": "https://www.roblox.com/login",
                     "websitePublicKey": public_key,
                     "funcaptchaApiJSSubdomain": "roblox-api.arkoselabs.com",
                     "data": json.dumps({"blob": blob})}}, timeout=30).json()
        if task.get("errorId"):
            raise RuntimeError(task["errorDescription"])
        tid = task["taskId"]
        for _ in range(60):
            time.sleep(5)
            res = requests.post(f"{base}/getTaskResult",
                                json={"clientKey": api_key, "taskId": tid},
                                timeout=20).json()
            if res.get("status") == "ready":
                return res["solution"]["token"]
        raise TimeoutError("캡차 타임아웃")
    return _solve