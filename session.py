import random
import re
import threading
import time
from typing import Any, Iterable
from urllib.parse import urlparse

import requests

from . import config, store

_COOKIE_RE = re.compile(r"\.ROBLOSECURITY=([^;]+)")


class AuthDead(Exception):
    """쿠키 회복 불가. 재로그인 또는 재삽입 필요."""


class RobloxSession:
    def __init__(self, cookie: str, passphrase: str | None = None):
        self.cookie = cookie
        self.passphrase = passphrase
        self._csrf: dict[str, str] = {}
        self._lock = threading.Lock()
        self._s = requests.Session()
        self._s.headers.update({
            "User-Agent": config.UA,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Origin": "https://www.roblox.com",
            "Referer": "https://www.roblox.com/",
        })
        self.stats = {"req": 0, "csrf": 0, "refresh": 0, "rotate": 0, "429": 0}

    def set_csrf(self, token: str, hosts: Iterable[str]) -> None:
        for h in hosts:
            self._csrf[h] = token

    def _harvest(self, r: requests.Response) -> None:
        for resp in list(r.history) + [r]:
            try:
                raw = resp.raw.headers.getlist("Set-Cookie")
            except Exception:
                raw = [resp.headers.get("Set-Cookie", "")]
            for line in raw:
                m = _COOKIE_RE.search(line or "")
                if not m:
                    continue
                new = m.group(1)
                if new and new != self.cookie:
                    self.cookie = new
                    self.stats["rotate"] += 1
                    store.save(new, self.passphrase)

    def request(self, method: str, url: str, *, retry_auth: bool = True,
                attempts: int = 3, **kw: Any) -> requests.Response:
        host = urlparse(url).netloc
        base_headers = dict(kw.pop("headers", None) or {})
        last: requests.Response | None = None

        for _ in range(attempts):
            headers = dict(base_headers)
            headers["Cookie"] = f".ROBLOSECURITY={self.cookie}"
            token = self._csrf.get(host)
            if token and method.upper() not in ("GET", "HEAD", "OPTIONS"):
                headers["X-CSRF-TOKEN"] = token

            last = self._s.request(method, url, headers=headers, timeout=25, **kw)
            self.stats["req"] += 1
            self._harvest(last)

            if last.status_code == 403:
                fresh = last.headers.get("x-csrf-token")
                if fresh and fresh != token:
                    self._csrf[host] = fresh
                    self.stats["csrf"] += 1
                    continue

            if last.status_code == 401:
                if retry_auth and self.refresh():
                    continue
                raise AuthDead("401 — 쿠키 만료, refresh 실패")

            if last.status_code == 429:
                self.stats["429"] += 1
                time.sleep(float(last.headers.get("retry-after", 3)) + random.random())
                continue

            return last

        return last  # type: ignore[return-value]

    def get(self, url: str, **kw):
        return self.request("GET", url, **kw)

    def post(self, url: str, **kw):
        return self.request("POST", url, **kw)

    def refresh(self) -> bool:
        with self._lock:
            before = self.cookie
            r = self.request("POST", f"{config.AUTH}/v1/session/refresh",
                             retry_auth=False, attempts=2)
            if r.status_code == 200 and self.cookie != before:
                self.stats["refresh"] += 1
                return True
            return False

    def whoami(self) -> dict:
        r = self.get(f"{config.USERS}/v1/users/authenticated")
        if r.status_code != 200:
            raise AuthDead(f"whoami {r.status_code} {r.text[:200]}")
        return r.json()