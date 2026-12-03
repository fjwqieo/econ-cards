"""IG_TOKEN 점검. 게시는 하지 않는다.

토큰 계열(EAA…/IG…), 토큰 유형·권한·만료, 게시할 인스타그램 계정 ID, 24시간 게시 한도를 확인한다.
토큰 값은 출력하지 않는다. 공개 저장소의 Actions 로그는 누구나 볼 수 있으므로
개인 이름이나 페이스북 사용자 ID도 출력하지 않는다.

GitHub Actions의 'Token check' 워크플로에서 실행한다(IG_TOKEN 시크릿 사용).
"""
from __future__ import annotations

import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ig_api import HOSTS, Graph, GraphError, load_token, token_family  # noqa: E402

KST = dt.timezone(dt.timedelta(hours=9))
NEEDED = ("instagram_basic", "instagram_content_publish")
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


def when(ts) -> str:
    if not ts:
        return "없음"
    return dt.datetime.fromtimestamp(int(ts), KST).strftime("%Y-%m-%d %H:%M KST")


def verify(g: Graph, candidates: dict[str, str]) -> list[dict]:
    """후보 ID마다 인스타그램 계정인지, 게시 한도를 읽을 수 있는지(=게시 권한) 확인한다."""
    ok = []
    for ig_id, source in candidates.items():
        try:
            info = g.get(ig_id, {"fields": "id,username,media_count"})
        except GraphError as e:
            if "nonexisting field" in (e.error.get("message") or ""):
                continue  # 인스타그램 계정이 아닌 노드(예: 페이스북 페이지)
            emit("warning", "계정 확인", f"ID {ig_id}({source}) 조회 실패: {e}")
            continue
        name = f"@{info.get('username', '?')}"
        try:
            data = g.get(f"{ig_id}/content_publishing_limit", {"fields": "config,quota_usage"}).get("data") or [{}]
            cfg = data[0].get("config", {})
            hours = int(cfg.get("quota_duration", 0)) // 3600
            quota = f"{data[0].get('quota_usage', '?')}/{cfg.get('quota_total', '?')}건({hours}시간 기준)"
        except GraphError as e:
            emit("error", "게시 한도", f"{name}(ID {ig_id}) 조회 실패. 게시 권한이 없을 수 있음: {e}")
            continue
        emit("notice", "게시 가능 계정",
             f"{name} · ID {ig_id} · 게시물 {info.get('media_count', '?')}개 · 게시 사용량 {quota} · 찾은 곳: {source}")
        ok.append({"id": ig_id, "username": info.get("username", "?")})
    return ok


def check_facebook(token: str) -> list[dict]:
    g = Graph("facebook", token)
    emit("info", "API 버전", g.detect_version() or "확인 못 함(버전 없이 호출)")

    dbg: dict = {}
    try:
        dbg = g.get("debug_token", {"input_token": token}).get("data", {})
    except GraphError as e:
        emit("warning", "토큰 정보", f"debug_token 조회 실패: {e}")
    if dbg:
        emit("info", "토큰 정보",
             f"유형 {dbg.get('type', '?')} · 앱 {dbg.get('application', '?')}({dbg.get('app_id', '?')})"
             f" · 유효 {'예' if dbg.get('is_valid') else '아니오'} · 만료 {when(dbg.get('expires_at'))}"
             f" · 데이터 접근 만료 {when(dbg.get('data_access_expires_at'))}")
        scopes = dbg.get("scopes") or []
        missing = [s for s in NEEDED if s not in scopes]
        emit("error" if missing else "info", "권한",
             (f"빠진 권한: {', '.join(missing)} · " if missing else "필요한 권한 있음 · ")
             + f"전체: {', '.join(scopes) or '없음'}")
        if not dbg.get("is_valid"):
            emit("error", "토큰 정보", "토큰이 유효하지 않습니다(만료·취소). 새 토큰을 발급해 IG_TOKEN 시크릿을 바꿔야 합니다.")
            return []

    candidates: dict[str, str] = {}
    lookups = (
        ("me/assigned_instagram_accounts", {"fields": "id,username"}, lambda item: item),
        ("me/accounts", {"fields": "instagram_business_account{id,username}", "limit": 100},
         lambda item: item.get("instagram_business_account")),
    )
    for path, params, pick in lookups:
        try:
            found = [pick(item) for item in g.get(path, params).get("data", [])]
            found = [f for f in found if f and f.get("id")]
            emit("info", "계정 찾기", f"/{path} → {len(found)}개")
            for f in found:
                candidates.setdefault(str(f["id"]), f"/{path}")
        except GraphError as e:
            emit("info", "계정 찾기", f"/{path} → 사용할 수 없음({e})")
    for gs in dbg.get("granular_scopes") or []:
        if gs.get("scope") in NEEDED:
            for tid in gs.get("target_ids") or []:
                candidates.setdefault(str(tid), f"권한 대상({gs['scope']})")
    return verify(g, candidates)


def check_instagram(token: str) -> list[dict]:
    g = Graph("instagram", token)
    emit("info", "API 버전", g.detect_version() or "확인 못 함(버전 없이 호출)")
    me = g.get("me", {"fields": "user_id,username,account_type"})
    emit("info", "토큰 정보",
         f"인스타그램 로그인 토큰 · 계정 유형 {me.get('account_type', '?')}"
         " · 이 종류는 보통 60일 뒤 만료되므로 자동 갱신이 필요함")
    return verify(g, {str(me.get("user_id") or me.get("id")): "/me"})


def finish(accounts: list[dict]) -> int:
    if accounts:
        ids = ", ".join(f"@{a['username']} = {a['id']}" for a in accounts)
        emit("notice", "결과", f"게시 준비 완료. 게시에 쓸 인스타그램 계정 ID: {ids}")
        code = 0
    else:
        emit("error", "결과", "게시할 수 있는 인스타그램 계정을 찾지 못했습니다. 위의 오류를 확인하세요.")
        code = 1
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write("## IG_TOKEN 점검 결과\n\n" + "\n".join(summary) + "\n")
    return code


def main() -> int:
    token = load_token()
    if not token:
        emit("error", "토큰 없음",
             "IG_TOKEN 시크릿이 비어 있습니다. 저장소 Settings → Secrets and variables → Actions를 확인하세요.")
        return finish([])
    family = token_family(token)
    emit("info", "토큰 계열", {
        "facebook": "EAA… → graph.facebook.com",
        "instagram": "IG… → graph.instagram.com",
        "unknown": "알 수 없는 형식 → 두 호스트 모두 시도",
    }[family])
    for fam in ([family] if family != "unknown" else ["facebook", "instagram"]):
        try:
            accounts = check_facebook(token) if fam == "facebook" else check_instagram(token)
        except GraphError as e:
            emit("error", "호출 실패", f"{HOSTS[fam]}: {e}")
            continue
        if accounts:
            return finish(accounts)
    return finish([])


if __name__ == "__main__":
    sys.exit(main())
