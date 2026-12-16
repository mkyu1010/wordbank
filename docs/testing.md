# 테스트 결과

측정일: 2026-12-16 (KST). 환경: Python 3.12, Flask 3.1.3, PyMySQL 1.2.4, gunicorn 23.0.0, 관리형 MySQL 호환 DB(TiDB)의 격리 사본. 운영 데이터베이스는 쓰지 않았습니다.

## 실행 명령

```bash
# 1. 알고리즘 단위 테스트 (DB 불필요)
python -m unittest tests.test_fsrs tests.test_fsrs_reference tests.test_algorithms -v

# 2. 통합 테스트 (실제 DB 스키마·시드가 있는 빈 격리 DB)
manus-webdev-test run --empty-db -- python -m unittest tests.test_app_e2e tests.test_backup_restore -v

# 3. 실제 gunicorn 서버 대상 HTTP 스모크 테스트
manus-webdev-test run --empty-db \
  --server "gunicorn --workers 1 --threads 8 --timeout 0 --bind 127.0.0.1:{{PORT}} wsgi:app" \
  --health /health --server-timeout 120s -- python -m unittest tests.test_http_smoke -v
```

## 결과 요약

| 묶음 | 결과 |
| --- | --- |
| 단위 테스트(`test_fsrs`, `test_fsrs_reference`, `test_algorithms`) | 14개 통과. 참조 케이스 36개(첫 평가 4, 1/3/7/14일 후 평가 16, 같은 날 평가 16) 포함 |
| 통합 테스트(`test_app_e2e`) | 12개 통과 |
| 백업·복구 테스트(`test_backup_restore`) | 1개 통과(왕복 후 행 수 보존, 기존 데이터 덮어쓰기 거부) |
| HTTP 스모크(`test_http_smoke`, 실제 gunicorn) | 1개 통과(회원가입 → 진단 → 학습 → 홈 → 내보내기 → 로그아웃 → 재로그인) |
| 시드 데이터 자동 검증 | 7,736개 항목 통과(형식·번역 누락·중복·길이·그룹 연결) |

## 통합 테스트가 확인하는 것

| 테스트 | 확인 내용 |
| --- | --- |
| `test_01_diagnosis_is_mandatory_bounded_and_covers_all_domains` | 가입 직후 `/`, `/learn`, `/books`, `/weak`, `/history`, 내보내기 접근이 모두 `/diagnosis`로 이동. 위조 문항 ID는 400. 진단은 5개 영역(어휘·다의어·숙어·문맥 추론·철자 구분)을 모두 묻고, 측정 시간은 300초 미만, 수준 5개 저장 |
| `test_02_diagnosis_expires_after_five_minutes` | 5분 경과한 미완료 진단은 다음 요청에서 즉시 종료 |
| `test_03_registration_login_logout_csrf_and_rate_limit` | 비밀번호는 평문이 아니라 PBKDF2 해시로 저장. 로그아웃, 새 기기 로그인, 중복 가입 거부. CSRF 토큰 없는 POST는 400. 같은 이름 8회 실패 후 9번째는 429, 다른 이름은 정상 |
| `test_04_study_records_once_and_edit_recomputes` | 평가 1건만 기록, FSRS 기대값과 기억 상태 일치, 같은 단어 재평가는 기록이 늘지 않음, 이전 단어 재열람 가능, 평가 수정 시 기록 수는 1건 유지·재계산, 이후 평가가 있으면 수정 거부, 잘못된 평점 400 |
| `test_05_device_sync_isolation_and_persistence` | 다른 클라이언트 로그인 시 같은 학습 수, 이미 평가한 단어 재평가 차단, 다른 사용자의 평가 기록 404, 다른 사용자의 내보내기에 데이터 없음, 새 프로세스가 같은 행을 읽음(재시작·재배포 후 유지 근거) |
| `test_06_books_crud_word_management_and_isolation` | 단어장 생성·이름 변경·삭제, 단어 추가·중복 무시·잘못된 입력 거부·CSV 가져오기(중복 방지), 단어 편집, 다른 사용자의 단어장·단어 수정·삭제·제거 404, 기본 단어 편집 404, 단어 삭제 시 진행 상태·기록 삭제, 단어장 삭제 시 항목 삭제 |
| `test_07_weak_words_and_relearning` | 실패 횟수 누적, 취약 목록 표시, 계획에 재학습 추가, 재학습 기록은 `relearn` 종류, 성공 시 실패 횟수 초기화 후 목록에서 제외 |
| `test_08_random_retrieval_test_does_not_touch_schedules` | 무작위 테스트 정답·오답 판정과 기록, 테스트 후 기억 상태 불변, 같은 토큰 재제출 400, 테스트 CSV 내보내기 |
| `test_09_plan_settings_and_home` | 학습 시간 범위 검증(5분 거부), 설정 저장과 계획 재생성, 학습 계획 중복 ID 없음, 신규 단어 상한, 학습 화면에 FSRS 표기 없음 |
| `test_10_export_and_anonymity` | 연구용 CSV 헤더·행 수, 사용자 이름 미포함, 익명 코드가 사용자별로 다르고 다른 사용자 내보내기에 없음 |
| `test_11_headers_cookies_and_https_configuration` | 보안 헤더, HttpOnly 쿠키, 로그인 응답 `Cache-Control: no-store`, `WORDBANK_HTTPS=1`일 때 Secure·SameSite=None |
| `test_12_answer_matching_and_input_limits` | 답안 매칭 규칙, 단어장 이름 길이 제한, 2MB 초과 업로드 413 |

## 브라우저·기기 확인

`tests/browser_check.py <미리보기 URL>`(Playwright + Chromium, 일회용 사용자는 끝나면 DB에서 삭제)로 실제 미리보기 사이트에서 다음을 수행했습니다.

- 회원가입 → 초기 진단 15문항(화면의 선택지를 클릭하고 제출) → 진단 결과 → 오늘의 학습 → 신규 묶음 → 학습 화면까지 이동.
- 키보드 단축키: Space(인출 연습 시작), Space(정답 확인), 3(평가) 순서로 누른 뒤, DB에서 학습 기록이 1건 저장된 것을 확인했습니다.
- 콘솔 오류 0건.
- PC(1366×850)와 iPad 세로(768×1024)·가로(1024×768, 터치) 뷰포트에서 홈·학습·단어장 화면을 캡처해 레이아웃을 확인했습니다(스크린샷은 제출 메시지에 첨부).
- 이 과정에서 실제 브라우저에서만 드러나는 버그를 발견해 수정했습니다. 다의어·의미 선택형 진단 문항이 선택지 위치 대신 의미 ID를 제출해 400 오류가 났고, 이를 선택지 위치를 제출하도록 고쳤습니다. 통합 테스트도 화면의 선택지 값을 그대로 제출하도록 보강했습니다.

## 남은 한계

- 동시성 테스트는 여러 클라이언트를 순차 호출한 형태이며, 실제 동시 요청 부하 테스트는 하지 않았습니다. 중복 방지는 DB 유일 키와 잠금에 의존합니다.
- 실제 모바일 사파리(아이패드) 기기에서의 터치 동작과 쿠키 동작은 브라우저 에뮬레이션 외에는 직접 확인하지 못했습니다.
- 인출 시간 보정의 학습 효과는 검증하지 않았습니다(실험적 기능).
- 관리형 DB가 유휴 시 연결을 닫을 수 있어, 연결 풀은 120초 이상 유휴 연결을 닫고 요청 단위로 재연결합니다. 장시간 비활성 후 첫 요청은 수 초 지연될 수 있습니다.
