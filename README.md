# econ-cards

매일 아침, 전날 경제 이슈를 카드뉴스(1080×1350 캐러셀)로 만들어 인스타그램에 게시하는 자동화 저장소입니다.
진행 계획과 콘텐츠·디자인 규칙은 [HANDOFF.md](HANDOFF.md)에 있습니다.

## 구조

```
posts/YYYY-MM-DD/     하루치 게시물
  src/*.html          카드 원본 (파일 이름 순서 = 캐러셀 순서)
  *.jpg               렌더링 결과, 인스타그램에 올라가는 이미지
  caption.txt         캡션 (예정)
render.py             HTML → JPEG(1080×1350) 렌더러
HANDOFF.md            진행 계획과 규칙
```

## 렌더링

```bash
pip install playwright
python -m playwright install chromium
python render.py posts/2026-12-03/src posts/2026-12-03
```

Google Fonts(Noto Sans KR, Inter)를 불러오므로 인터넷 연결이 필요합니다.
