# econ-cards

매일 아침, 전날 경제 이슈를 카드뉴스(1080×1350 캐러셀)로 만들어 인스타그램에 게시하는 자동화 저장소입니다.
진행 계획과 콘텐츠·디자인 규칙은 [HANDOFF.md](HANDOFF.md)에 있습니다.

## 구조

```
posts/YYYY-MM-DD/     하루치 게시물
  src/*.html          카드 원본 (파일 이름 순서 = 캐러셀 순서)
  *.jpg               렌더링 결과, 인스타그램에 올라가는 이미지
  caption.txt         캡션 (첫 줄은 날짜가 들어간 제목: 중복 게시 확인에 씀)
  HOLD                (있으면 그날 게시 보류)
render.py             HTML → JPEG(1080×1350) 렌더러
scripts/              인스타그램 Graph API 스크립트
.github/workflows/    GitHub Actions 워크플로
HANDOFF.md            진행 계획과 규칙
```

## 렌더링

```bash
pip install playwright
python -m playwright install chromium
python render.py posts/2026-12-03/src posts/2026-12-03
```

Google Fonts(Noto Sans KR, Inter)를 불러오므로 인터넷 연결이 필요합니다.

## 워크플로 (GitHub Actions)

- **Token check** (수동 실행): `IG_TOKEN` 시크릿의 종류·권한·만료, 게시할 인스타그램 계정 ID, 게시 한도를 확인합니다. 게시는 하지 않습니다.
  실행: Actions 탭 → Token check → Run workflow. 결과는 실행 화면의 Summary에 정리됩니다.
- **Publish**: `posts/<날짜>/`의 JPEG(파일 이름 순서)와 `caption.txt`를 캐러셀로 게시합니다.
  - 수동 실행: Actions 탭 → Publish → Run workflow. `date`를 비우면 어제(한국시간) 폴더입니다.
    `mode`는 기본값 `dry-run`이고, 이때는 게시 직전(컨테이너 FINISHED)까지만 확인하고 게시하지 않습니다. 실제 게시는 `publish`.
  - 예약 실행: 매일 07:30 KST. 저장소 변수 `AUTO_PUBLISH`가 `on`일 때만 돕니다(Settings → Secrets and variables → Actions → Variables).
  - 보류: `posts/<날짜>/HOLD` 파일을 만들면 그날은 게시하지 않습니다(GitHub 웹에서 Add file → Create new file).
  - 중복 방지: 캡션 첫 줄이 같은 게시물이 이미 계정에 있으면 다시 올리지 않습니다.
  - 이미지 주소: GitHub Pages(`https://fjwqieo.github.io/econ-cards/…`)를 쓰고, 안 되면 raw 주소로 바꿉니다. 어느 쪽이든 저장소 파일과 내용이 같은지 확인한 뒤 씁니다.
  - 계정: 토큰으로 자동으로 찾습니다. 여러 개면 저장소 변수 `IG_USER_ID`에 게시할 계정 ID를 넣습니다.
