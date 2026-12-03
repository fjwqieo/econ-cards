"""Instagram Graph API 호출 도우미와 실행 결과 출력 (표준 라이브러리만 사용).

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
NEEDED_SCOPES = ("instagram_basic", "instagram_content_publish")


# ---------------------------------------------------------------- 출력 (Actions 주석 + Summary)

IN_ACTIONS = os.environ.get("GITHUB_ACTIONS") == "true"
summary: list[str] = []


def emit(kind: str, title: str, text: str) -> None:
    """kind: info / notice / warning / error. notice 이상은 Actions 실행 화면 상단에도 표시된다."""
    if IN_ACTIONS and kind != "info":
        data = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::{kind} title={title}::{data}", flush=True)
    else:
        print(f"[{title}] {text}", flush=True)
    mark = {"info": "", "notice": "", "warning": "(주의) ", "error": "(실패) "}[kind]
    summary.append(f"- {mark}**{title}**: {text}")


def write_summary(heading: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"## {heading}\n\n" + "\n".join(summary) + "\n")


# ---------------------------------------------------------------- Graph API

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

    @property
    def message(self) -> str:
        return self.error.get("error_user_msg") or self.error.get("message") or ""

    def describe(self) -> str:
        e = self.error
        parts = [f"HTTP {self.status}" if self.status else "네트워크 오류"]
        for key in ("code", "error_subcode", "type"):
            if e.get(key) is not None:
                parts.append(f"{key}={e[key]}")
        text = " ".join(parts) + (f": {self.message}" if self.message else "")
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
            with urllib.request.urlopen(req, timeout=120) as resp:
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


def find_candidates(g: Graph, debug: dict | None = None) -> tuple[dict[str, str], list[str]]:
    """EAA 토큰으로 게시 후보 인스타그램 계정 ID를 찾는다.

    돌려주는 값: ({계정 ID: 찾은 곳}, 조회 기록). 통합 로그인·시스템 사용자 토큰은
    /me/assigned_instagram_accounts에서, 페이스북 페이지 연결형은 /me/accounts에서 나온다.
    """
    candidates: dict[str, str] = {}
    notes: list[str] = []
    lookups = (
        ("me/assigned_instagram_accounts", {"fields": "id,username"}, lambda item: item),
        ("me/accounts", {"fields": "instagram_business_account{id,username}", "limit": 100},
         lambda item: item.get("instagram_business_account")),
    )
    for path, params, pick in lookups:
        try:
            found = [pick(item) for item in g.get(path, params).get("data", [])]
            found = [f for f in found if f and f.get("id")]
            notes.append(f"/{path} → {len(found)}개")
            for f in found:
                candidates.setdefault(str(f["id"]), f"/{path}")
        except GraphError as e:
            notes.append(f"/{path} → 사용할 수 없음({e})")
    for gs in (debug or {}).get("granular_scopes") or []:
        if gs.get("scope") in NEEDED_SCOPES:
            for tid in gs.get("target_ids") or []:
                candidates.setdefault(str(tid), f"권한 대상({gs['scope']})")
    return candidates, notes


def is_not_instagram(e: GraphError) -> bool:
    """후보 ID가 인스타그램 계정이 아닌 노드(예: 페이스북 페이지)라서 난 오류인지."""
    return "nonexisting field" in e.message
