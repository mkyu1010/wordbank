# 서버 및 데이터베이스 구성

## 실행 구조

| 항목 | 구성 |
| --- | --- |
| 애플리케이션 | Python 3.12 + Flask (WSGI 앱 `wsgi:app`) |
| 프로덕션 서버 | gunicorn 1 worker, 8 스레드, `--timeout 0`(요청 시간 제한 없음), `PORT` 환경변수 포트에 바인딩 (`Dockerfile`) |
| 배포 형태 | Docker 컨테이너(Manus 관리형 호스팅). 헬스체크 경로 `/health` (비로그인 200) |
| 개발 미리보기 | `WORDBANK_HTTPS=1 python wsgi.py` (0.0.0.0:3000) |
| 데이터베이스 | Manus 관리형 MySQL 호환 데이터베이스(TiDB). `DATABASE_URL` 환경변수로 접속. TLS 연결 |
| 세션 | 서명된 쿠키(비밀키는 DB의 `meta` 테이블에 보관 → 재시작·재배포 후에도 세션 유지) |

사용자 계정, 학습 기록, 진행 상태, 단어장은 모두 서버 DB에 저장됩니다. 컨테이너 파일 시스템에는 사용자 데이터를 저장하지 않으므로 재배포·재시작 후에도 데이터가 유지됩니다. 같은 계정으로 PC·아이패드에서 로그인하면 같은 데이터를 사용합니다.

> 참고: 사용자가 PostgreSQL을 우선 요청했지만, 이 호스팅 환경이 제공하는 영구 데이터베이스는 MySQL 호환이며 PostgreSQL을 제공하지 않습니다. 컨테이너 파일 시스템은 휘발성이므로 SQLite는 "영구 저장" 요구를 만족하지 못해 채택하지 않았습니다. 관리형 MySQL은 같은 관계형 DB 모델이므로 앱 코드는 표준 SQL과 PyMySQL만 사용합니다.

## 환경변수

| 이름 | 필수 | 설명 |
| --- | --- | --- |
| `DATABASE_URL` | 예 | `mysql://user:password@host:port/database` 형식 DSN. 플랫폼이 자동 주입 |
| `WORDBANK_HTTPS` | 배포 | `1`이면 세션 쿠키 Secure, SameSite=None, HSTS 헤더 적용 |
| `WORDBANK_SECRET` | 아니오 | 지정하면 세션 비밀키를 DB 대신 이 값 사용 |

## 보안 설정

- 비밀번호: werkzeug PBKDF2-SHA256(scrypt 대체 가능) 해시로 저장, 평문 저장 없음. 사용자 이름 존재 여부와 무관하게 동일한 시간 비용.
- HTTPS: 배포 URL은 HTTPS이며 `WORDBANK_HTTPS=1`로 Secure 쿠키와 HSTS를 적용.
- CSRF: 세션별 토큰(`hmac.compare_digest` 비교), 모든 POST 요청 검증.
- 로그인 요청 제한: 사용자+IP 기준 15분 내 8회, IP 기준 20회 실패 시 429 응답. 실패 횟수는 DB(`login_attempts`)에 저장.
- 사용자별 접근 권한: 단어장·단어·평가 기록 조회/수정 시 소유자 검증. 다른 사용자의 리소스는 404 처리.
- 응답 헤더: `X-Content-Type-Options`, `Referrer-Policy`, CSP, 인증 페이지 `Cache-Control: no-store`.
- 입력 제한: 업로드 2MB, CSV 1,000행, 길이 제한, 평가값 1~4 및 시간 0~86,400초 검증.

## 데이터베이스 테이블

| 테이블 | 내용 |
| --- | --- |
| `meta` | 시드 버전, 세션 비밀키 |
| `users` | 계정, 비밀번호 해시, 종합/영역별 수준, 하루 학습 시간, 보정 설정, 진행 중인 진단 상태 |
| `meanings` | 기본 어휘(owner_id=0)와 사용자 단어(owner_id=사용자 ID): 단어, 의미, 품사, 예문, 한국어 해석, 분류, 수준, 뉘앙스 메모, 연상 메모, 유의어군, 혼동 어휘군 |
| `confusables` | 혼동 어휘군별 구분 설명 |
| `books`, `book_items` | 사용자 단어장과 단어 목록 |
| `progress` | 사용자×의미별 FSRS 기억 상태(난이도·안정성·마지막 평가·다음 복습 시각·실패 횟수) |
| `logs` | 평가 기록(사용자, 의미, 구분 study/relearn, 평점, 응답 시간, 기준 간격, 보정 계수, 최종 간격, 날짜, 수정 여부, 이전 상태 스냅샷). `(user, meaning, kind, day)` 유일 → 같은 날 중복 기록 방지 |
| `tests` | 무작위 인출 테스트 결과(정답 여부, 응답 시간) — 학습 기록과 분리 |
| `plans` | 일자별 학습 계획(복습→재학습→신규 묶음 순서) |
| `login_attempts` | 로그인 실패 기록(요청 제한용, 24시간 이상 지난 행은 정리) |

## 연결 관리

`database.py`의 소형 연결 풀이 요청마다 연결을 재사용하고, 120초 이상 유휴 연결은 닫습니다(DB 서버가 약 340초 유휴 시 연결을 닫기 때문). 연결 유실(2006/2013/2014/2055) 발생 시 요청 단위로 1회 재연결 후 재시도합니다.

## 마이그레이션 및 시드

앱 시작 시 `database.init()`이 테이블을 `CREATE TABLE IF NOT EXISTS`로 생성하고, `meta.seed_version`이 현재 버전과 다를 때만 `data/seed/*.csv`를 적재합니다. 재시작 시에는 버전 확인 쿼리만 수행하므로 빠르고, 사용자 수정 데이터를 덮어쓰지 않습니다. 시드는 `INSERT ... ON DUPLICATE KEY UPDATE`로 기본 어휘(owner_id=0)만 갱신합니다.

## 백업

`python scripts/backup.py [출력폴더]` → 모든 테이블을 CSV로 덤프한 zip 생성. 복구는 `python scripts/restore.py <zip> [--force]`. 자세한 내용은 `docs/backup.md`.
