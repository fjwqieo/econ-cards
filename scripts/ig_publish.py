"""posts/<날짜>/ 의 JPEG 캐러셀과 caption.txt를 인스타그램에 게시한다.

모드 (환경변수 MODE)
  dry-run  검사 → 이미지 공개 주소 확인 → 컨테이너 생성 → FINISHED 확인까지만. 게시하지 않는다.
           만든 컨테이너는 게시하지 않으면 24시간 뒤 자동으로 만료된다.
  publish  위 과정 뒤 media_publish로 실제 게시한다.

게시하지 않고 정상 종료하는 경우
  - posts/<날짜>/HOLD 파일이 있을 때 (보류)
  - 캡션 첫 줄이 같은 게시물이 이미 계정에 있을 때 (중복 게시 방지)
  - 예약 실행인데 그날 폴더가 없을 때

환경변수
  IG_TOKEN(필수) · MODE · POST_DATE(YYYY-MM-DD, 비우면 어제 한국시간) · IG_USER_ID(선택)
  GITHUB_REPOSITORY · GITHUB_SHA · GH_TOKEN(Pages 사용 여부 확인용) · PAGES_WAIT(Pages 배포 대기 초)
토큰 값은 출력하지 않는다.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ig_api import (  # noqa: E402
    Graph, GraphError, emit, find_candidates, is_not_instagram, load_token, summary,
    token_family, write_summary,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
KST = dt.timezone(dt.timedelta(hours=9))
WIDTH, HEIGHT = 1080, 1350
MAX_IMAGES = 20          # 최신 문서 기준. 막히면 10장으로 줄일 것(HANDOFF)
MAX_BYTES = 8 * 1024 * 1024
MAX_CAPTION = 2200
MAX_HASHTAGS = 30
sleep = time.sleep       # 테스트에서 바꿔 끼울 수 있게


class Stop(Exception):
    """게시하지 않고 정상 종료."""


class Fail(Exception):
    """실패로 종료."""


# ---------------------------------------------------------------- 로컬 검사

def jpeg_size(data: bytes) -> tuple[int, int]:
    if data[:2] != b"\xff\xd8":
        raise ValueError("JPEG 파일이 아님")
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h = int.from_bytes(data[i + 5:i + 7], "big")
            w = int.from_bytes(data[i + 7:i + 9], "big")
            return w, h
        i += 2 + length
    raise ValueError("이미지 크기 정보를 찾지 못함")


def load_post(folder: pathlib.Path) -> tuple[list[pathlib.Path], dict[str, str], str]:
    images = sorted(folder.glob("*.jpg"))
    if not 2 <= len(images) <= MAX_IMAGES:
        raise Fail(f"이미지는 2~{MAX_IMAGES}장이어야 합니다(현재 {len(images)}장, *.jpg만 셉니다).")
    hashes = {}
    for p in images:
        data = p.read_bytes()
        if len(data) > MAX_BYTES:
            raise Fail(f"{p.name}: 8MB를 넘습니다({len(data) // 1024}KB).")
        try:
            size = jpeg_size(data)
        except ValueError as e:
            raise Fail(f"{p.name}: {e}") from None
        if size != (WIDTH, HEIGHT):
            raise Fail(f"{p.name}: {size[0]}×{size[1]}입니다. 모든 장을 {WIDTH}×{HEIGHT} 크기로 맞춰야 합니다.")
        hashes[p.name] = hashlib.sha256(data).hexdigest()

    cap_path = folder / "caption.txt"
    if not cap_path.is_file():
        raise Fail(f"{cap_path.relative_to(ROOT)} 파일이 없습니다.")
    caption = cap_path.read_text(encoding="utf-8").strip()
    if not caption:
        raise Fail("caption.txt가 비어 있습니다.")
    tags = re.findall(r"#[^\s#]+", caption)
    if len(caption) > MAX_CAPTION:
        raise Fail(f"캡션이 {len(caption)}자입니다. {MAX_CAPTION}자 이하로 줄여야 합니다.")
    if len(tags) > MAX_HASHTAGS:
        raise Fail(f"해시태그가 {len(tags)}개입니다. {MAX_HASHTAGS}개 이하로 줄여야 합니다.")
    emit("info", "검사", f"이미지 {len(images)}장(전부 {WIDTH}×{HEIGHT} JPEG) · 캡션 {len(caption)}자 · 해시태그 {len(tags)}개")
    return images, hashes, caption


# ---------------------------------------------------------------- 이미지 공개 주소

def fetch_problem(url: str, want_sha: str) -> str | None:
    """주소에서 받은 내용이 저장소 파일과 같으면 None, 아니면 문제 설명."""
    req = urllib.request.Request(url, headers={"User-Agent": "econ-cards-publisher"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            ctype = resp.headers.get("Content-Type", "")
            body = resp.read()
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}"
    except (urllib.error.URLError, OSError) as e:
        return f"접속 실패({getattr(e, 'reason', e)})"
    if not ctype.startswith("image/jpeg"):
        return f"Content-Type이 {ctype or '없음'}"
    if hashlib.sha256(body).hexdigest() != want_sha:
        return "내용이 저장소 파일과 다름(아직 배포 전일 수 있음)"
    return None


def pages_enabled() -> bool | None:
    """GitHub API로 Pages가 켜져 있는지 본다. 알 수 없으면 None."""
    token, repo = os.environ.get("GH_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return None
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/pages", headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "econ-cards-publisher"})
    try:
        with urllib.request.urlopen(req, timeout=30):
            return True
    except urllib.error.HTTPError as e:
        return False if e.code == 404 else None
    except (urllib.error.URLError, OSError):
        return None


def public_urls(date: str, hashes: dict[str, str]) -> dict[str, str]:
    """인스타그램이 내려받을 공개 주소. GitHub Pages가 우선이고, 안 되면 raw 주소."""
    repo = os.environ.get("GITHUB_REPOSITORY", "fjwqieo/econ-cards")
    owner, name = repo.split("/", 1)
    pages = os.environ.get("PAGES_BASE") or f"https://{owner.lower()}.github.io/{name}"
    raw = os.environ.get("RAW_BASE") or f"https://raw.githubusercontent.com/{repo}/{os.environ.get('GITHUB_SHA', 'main')}"

    def urls_for(base: str) -> dict[str, str]:
        # ?v=내용 해시: CDN에 남은 옛 파일 대신 지금 파일을 받게 한다
        return {n: f"{base}/posts/{date}/{n}?v={h[:12]}" for n, h in hashes.items()}

    def problems(urls: dict[str, str]) -> dict[str, str]:
        found = {}
        for n, u in urls.items():
            p = fetch_problem(u, hashes[n])
            if p:
                found[n] = p
        return found

    enabled = pages_enabled()
    if enabled is False:
        emit("info", "이미지 주소", "GitHub Pages가 꺼져 있어 raw 주소를 씁니다.")
    else:
        wait = int(os.environ.get("PAGES_WAIT", "300"))
        deadline = time.monotonic() + wait
        urls = urls_for(pages)
        while True:
            bad = problems(urls)
            if not bad:
                emit("info", "이미지 주소", f"GitHub Pages({pages}) · {len(urls)}장 모두 저장소 파일과 같음")
                return urls
            if time.monotonic() >= deadline:
                first = next(iter(bad.items()))
                emit("warning", "이미지 주소",
                     f"Pages에서 {len(bad)}장을 확인하지 못해 raw 주소로 바꿉니다(예: {first[0]} {first[1]}).")
                break
            sleep(20)

    urls = urls_for(raw)
    bad = problems(urls)
    if bad:
        first = next(iter(bad.items()))
        raise Fail(f"이미지 공개 주소를 확인하지 못했습니다: {len(bad)}장(예: {first[0]} {first[1]}).")
    emit("info", "이미지 주소", f"raw 주소 · {len(urls)}장 모두 저장소 파일과 같음")
    return urls


# ---------------------------------------------------------------- 인스타그램

def resolve_account(g: Graph) -> tuple[str, str]:
    forced = os.environ.get("IG_USER_ID", "").strip()
    if forced:
        info = g.get(forced, {"fields": "id,username"})
        return forced, info.get("username", "?")
    if g.family == "instagram":
        me = g.get("me", {"fields": "user_id,username"})
        return str(me.get("user_id") or me.get("id")), me.get("username", "?")
    candidates, notes = find_candidates(g)
    accounts = []
    for ig_id in candidates:
        try:
            info = g.get(ig_id, {"fields": "id,username,media_count"})
        except GraphError as e:
            if is_not_instagram(e):
                continue
            raise
        accounts.append((ig_id, info.get("username", "?")))
    if len(accounts) == 1:
        return accounts[0]
    if not accounts:
        raise Fail("게시할 인스타그램 계정을 찾지 못했습니다(" + "; ".join(notes) + "). Token check를 먼저 돌려 보세요.")
    listed = ", ".join(f"@{u}={i}" for i, u in accounts)
    raise Fail(f"계정이 여러 개입니다({listed}). 저장소 변수 IG_USER_ID에 게시할 계정 ID를 넣으세요.")


def first_line(text: str) -> str:
    return next((ln.strip() for ln in text.splitlines() if ln.strip()), "")


def find_duplicate(g: Graph, ig_id: str, caption: str) -> dict | None:
    head = first_line(caption)
    recent = g.get(f"{ig_id}/media", {"fields": "id,caption,permalink,timestamp", "limit": 25}).get("data", [])
    return next((m for m in recent if first_line(m.get("caption") or "") == head), None)


def wait_finished(g: Graph, ids: list[str], label: str) -> None:
    """컨테이너가 모두 FINISHED가 될 때까지 확인. 간격을 늘려 가며 최대 약 5분."""
    pending, waited = list(ids), 0
    for delay in (5, 10, 15, 30, 60, 60, 60, 60):
        sleep(delay)
        waited += delay
        still = []
        for cid in pending:
            st = g.get(cid, {"fields": "status_code,status"})
            code = st.get("status_code")
            if code in ("ERROR", "EXPIRED"):
                raise Fail(f"{label} 컨테이너 상태 {code}: {st.get('status', '')}")
            if code != "FINISHED":
                still.append((cid, code))
        if not still:
            emit("info", "컨테이너", f"{label} {len(ids)}개 FINISHED({waited}초)")
            return
        pending = [cid for cid, _ in still]
    raise Fail(f"{label} 컨테이너 {len(pending)}개가 {waited}초 안에 FINISHED가 되지 않았습니다(마지막 상태 {still[0][1]}).")


def hint(e: GraphError, stage: str) -> str:
    msg = e.message.lower()
    if stage == "carousel" and ("children" in msg or "carousel" in msg):
        return " → 캐러셀 장수 제한일 수 있습니다. 10장(표지 + 이슈 8 + 마무리)으로 줄여서 다시 시도해야 할 수 있습니다."
    if stage == "item" and ("download" in msg or "uri" in msg or e.error.get("error_subcode") == 2207052):
        return " → 인스타그램이 이미지 주소를 내려받지 못했습니다. 공개 주소(Pages/raw)를 확인하세요."
    return ""


def run() -> None:
    token = load_token()
    if not token:
        raise Fail("IG_TOKEN 시크릿이 비어 있습니다.")
    mode = (os.environ.get("MODE") or "dry-run").strip()
    if mode not in ("dry-run", "publish"):
        raise Fail(f"MODE는 dry-run 또는 publish여야 합니다(현재 {mode}).")
    scheduled = os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    date = (os.environ.get("POST_DATE") or "").strip() or \
        (dt.datetime.now(KST).date() - dt.timedelta(days=1)).isoformat()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise Fail(f"날짜 형식은 YYYY-MM-DD여야 합니다(현재 {date}).")
    emit("info", "대상", f"posts/{date} · 모드 {mode}" + (" · 예약 실행" if scheduled else " · 수동 실행"))

    folder = ROOT / "posts" / date
    if not folder.is_dir():
        if scheduled:
            raise Stop(f"posts/{date} 폴더가 없어 게시할 것이 없습니다.")
        raise Fail(f"posts/{date} 폴더가 없습니다.")
    if (folder / "HOLD").exists():
        raise Stop(f"posts/{date}/HOLD 파일이 있어 보류합니다. 게시하려면 HOLD 파일을 지우고 다시 실행하세요.")
    images, hashes, caption = load_post(folder)

    family = token_family(token)
    if family == "unknown":
        raise Fail("토큰 형식을 알 수 없습니다(EAA…/IG…가 아님). Token check를 먼저 돌려 보세요.")
    g = Graph(family, token)
    emit("info", "API 버전", g.detect_version() or "확인 못 함(버전 없이 호출)")
    ig_id, username = resolve_account(g)
    emit("info", "계정", f"@{username} · ID {ig_id}")

    dup = find_duplicate(g, ig_id, caption)
    if dup:
        raise Stop(f"캡션 첫 줄이 같은 게시물이 이미 있어 다시 올리지 않습니다: {dup.get('permalink', dup.get('id'))}")

    urls = public_urls(date, hashes)

    children = []
    for p in images:
        try:
            children.append(g.post(f"{ig_id}/media", {"image_url": urls[p.name], "is_carousel_item": "true"})["id"])
        except GraphError as e:
            raise Fail(f"{p.name} 컨테이너 생성 실패: {e}{hint(e, 'item')}") from None
    emit("info", "컨테이너", f"이미지 {len(children)}개 생성")
    wait_finished(g, children, "이미지")

    try:
        carousel = g.post(f"{ig_id}/media", {
            "media_type": "CAROUSEL", "children": ",".join(children), "caption": caption})["id"]
    except GraphError as e:
        raise Fail(f"캐러셀 컨테이너 생성 실패: {e}{hint(e, 'carousel')}") from None
    wait_finished(g, [carousel], "캐러셀")

    if mode == "dry-run":
        emit("notice", "점검 완료",
             f"{len(children)}장 캐러셀이 게시 직전까지 준비됐습니다. dry-run이라 게시하지 않았습니다"
             "(만든 컨테이너는 24시간 뒤 자동 만료).")
        return

    try:  # 실패해도 자동 재시도하지 않는다(중복 게시 위험). 다시 실행하면 중복 검사가 먼저 돈다.
        media_id = g.post(f"{ig_id}/media_publish", {"creation_id": carousel})["id"]
    except GraphError as e:
        raise Fail(f"게시(media_publish) 실패: {e}. 다시 실행하기 전에 인스타그램에 올라갔는지 먼저 확인하세요.") from None
    try:
        info = g.get(media_id, {"fields": "permalink,timestamp"})
        where = f"{info.get('permalink', '')} ({info.get('timestamp', '')})"
    except GraphError:
        where = f"media ID {media_id}"
    emit("notice", "게시 완료", f"@{username} · {len(children)}장 · {where}")


def main() -> int:
    summary.clear()
    code = 0
    try:
        run()
    except Stop as e:
        emit("notice", "게시 안 함", str(e))
    except Fail as e:
        emit("error", "실패", str(e))
        code = 1
    except GraphError as e:
        emit("error", "API 오류", str(e))
        code = 1
    write_summary("인스타그램 게시 결과")
    return code


if __name__ == "__main__":
    sys.exit(main())
