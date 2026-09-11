# 의존성

의존성은 최소로 유지한다. 현재 둘뿐이고 둘 다 순수 파이썬이라
GitHub Actions 설치가 몇 초면 끝난다.

| 패키지 | 왜 필요한가 |
|---|---|
| `PyYAML` | 설정 파일 파싱. **설정에 달린 주석이 이 프로젝트에서는 문서 역할**을 하므로 JSON 으로 바꾸지 않고 YAML 을 유지한다 |
| `feedparser` | RSS/Atom 파싱 |

## feedparser 를 직접 만들지 않는 이유

검증한 26개 피드에서 실제로 확인된 문제들이다.

- RSS 2.0 과 Atom 이 섞여 있다 (`<item>` vs `<entry>`)
- 날짜 형식이 피드마다 다르다 (RFC 822, ISO 8601, 변형들)
- Mistral 은 `content-type` 을 `text/plain` 으로 보낸다
- 일부 피드가 규격에서 조금씩 벗어난다

## 쓰지 않는 것

| 후보 | 왜 안 쓰나 |
|---|---|
| `requests` | Notion 연동과 피드 수집 모두 표준 라이브러리 `urllib` 로 충분하다 |
| `notion-client` | 공식 SDK 가 있지만 우리가 쓰는 엔드포인트가 몇 개뿐이라 직접 호출이 더 투명하다. `scripts/notion_lib.py` 참조 |
| `PIL` / `matplotlib` | 그래프 PNG 는 `zlib`+`struct` 로 직접 인코딩한다. matplotlib 은 numpy 까지 약 50MB 를 끌고 온다. `scripts/chart.py` 참조 |
| `beautifulsoup4` | 인덱스 폴러는 DOM 이 아니라 URL 패턴만 본다. 정규식으로 충분하다 |

## requirements.txt 는 ASCII 만 쓴다

한글 주석을 넣었다가 실패했다. **오래된 pip 는 한국어 로케일 Windows 에서 이 파일을 cp949 로 디코딩**하려다 UnicodeDecodeError 로 죽는다.

```
UnicodeDecodeError: 'cp949' codec can't decode byte 0xec
```

그래서 설명은 이 문서에 두고 `requirements.txt` 는 순수 ASCII 로 유지한다.

## 파이썬 버전

개발 환경이 3.9 다. 3.10+ 문법(`match`, `X | Y` 타입 표기)을 쓰지 않는다.
