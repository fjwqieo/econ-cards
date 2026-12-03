"""Instagram Graph API 호출 도우미 (표준 라이브러리만 사용).

토큰은 절대 출력하지 않는다. 요청 URL은 로그에 남기지 않고, 오류 메시지에 토큰 문자열이
섞여 오면 ***로 지운다. 공개 저장소의 Actions 로그는 누구나 볼 수 있다는 점도 기억할 것.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

HOSTS = {
    "facebook": "https://graph.facebook.com",    # EAA… 토큰 (페이스북·통합 로그인, 시스템 사용자)
    "instagram": "https://graph.instagram.com",  # IG… 토큰 (인스타그램 로그인)
}


def load_token() -> str:
    return os.environ.get("IG_TOKEN", "").strip()


def token_family(token: str) -> str:
    """앞 글자만 보고 토큰 계열을 판별한다. 값 자체는 어디에도 출력하지 않는다."""
    if token.startswith("EAA"):
        return "facebook"
    if token.startswith("IG"):
        return "instagram"
    return "unknown"


class GraphError(Exception):
    def __init__(self, status: int, error: dict | None):
        self.status = status
        self.error = error or {}
        super().__init__(self.describe())

    @property
    def code(self):
        return self.error.get("code")

    def describe(self) -> str:
        e = self.error
        parts = [f"HTTP {self.status}" if self.status else "네트워크 오류"]
        for key in ("code", "error_subcode", "type"):
            if e.get(key) is not None:
                parts.append(f"{key}={e[key]}")
        msg = e.get("error_user_msg") or e.get("message") or ""
        text = " ".join(parts) + (f": {msg}" if msg else "")
        if e.get("fbtrace_id"):
            text += f" (fbtrace_id={e['fbtrace_id']})"
        return text


class Graph:
    def __init__(self, family: str, token: str, version: str | None = None):
        self.family = family
        self.base = HOSTS[family]
        self._token = token
        self.version = version

    def _scrub(self, text: str) -> str:
        return text.replace(self._token, "***") if self._token else text

    def request(self, method: str, path: str, params: dict | None = None):
        """(응답 JSON, 응답 헤더)를 돌려준다. 실패하면 GraphError."""
        params = {k: v for k, v in (params or {}).items() if v is not None}
        params["access_token"] = self._token
        prefix = f"/{self.version}" if self.version else ""
        url = f"{self.base}{prefix}/{path.lstrip('/')}"
        body = urllib.parse.urlencode(params)
        if method == "GET":
            req = urllib.request.Request(f"{url}?{body}", method="GET")
        else:  # POST는 토큰을 URL이 아닌 본문에 싣는다
            req = urllib.request.Request(url, data=body.encode(), method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read()
                headers = resp.headers
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                err = json.loads(raw).get("error") or {}
            except ValueError:
                err = {"message": raw[:300].decode("utf-8", "replace")}
            err = {k: self._scrub(v) if isinstance(v, str) else v for k, v in err.items()}
            raise GraphError(exc.code, err) from None
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise GraphError(0, {"message": self._scrub(str(reason))}) from None
        return (json.loads(raw) if raw else {}), headers

    def get(self, path: str, params: dict | None = None) -> dict:
        return self.request("GET", path, params)[0]

    def post(self, path: str, params: dict | None = None) -> dict:
        return self.request("POST", path, params)[0]

    def detect_version(self) -> str | None:
        """버전 없이 /me를 불러 응답 헤더 facebook-api-version을 읽는다.

        새로 만든 앱은 만든 시점의 최신 버전이 기본값이라, 이 값을 이후 호출에 고정해 쓴다.
        """
        fields = "id" if self.family == "facebook" else "user_id"
        _, headers = self.request("GET", "me", {"fields": fields})
        version = headers.get("facebook-api-version")
        if version:
            self.version = version
        return version
