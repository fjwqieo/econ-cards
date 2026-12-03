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
from ig_api import (  # noqa: E402
    HOSTS, NEEDED_SCOPES, Graph, GraphError, emit, find_candidates, is_not_instagram,
    load_token, summary, token_family, write_summary,
)

KST = dt.timezone(dt.timedelta(hours=9))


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
            if not is_not_instagram(e):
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
        missing = [s for s in NEEDED_SCOPES if s not in scopes]
        emit("error" if missing else "info", "권한",
             (f"빠진 권한: {', '.join(missing)} · " if missing else "필요한 권한 있음 · ")
             + f"전체: {', '.join(scopes) or '없음'}")
        if not dbg.get("is_valid"):
            emit("error", "토큰 정보", "토큰이 유효하지 않습니다(만료·취소). 새 토큰을 발급해 IG_TOKEN 시크릿을 바꿔야 합니다.")
            return []

    candidates, notes = find_candidates(g, dbg)
    for note in notes:
        emit("info", "계정 찾기", note)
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
    else:
        emit("error", "결과", "게시할 수 있는 인스타그램 계정을 찾지 못했습니다. 위의 오류를 확인하세요.")
    write_summary("IG_TOKEN 점검 결과")
    return 0 if accounts else 1


def main() -> int:
    summary.clear()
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
