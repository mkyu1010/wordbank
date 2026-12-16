# 데이터 백업 방법

모든 사용자 데이터는 서버 데이터베이스에 있으므로 백업은 DB 전체 덤프로 수행합니다.

## 백업

```bash
# DATABASE_URL 환경변수가 설정된 환경(Manus 프로젝트 디렉터리)에서 실행
python scripts/backup.py backups
# → backups/wordbank-backup-YYYYmmdd-HHMMSS.zip
```

zip 안에는 테이블별 CSV(`meta`, `users`, `meanings`, `confusables`, `books`, `book_items`, `progress`, `logs`, `tests`, `plans`, `login_attempts`)와 `manifest.json`(행 수, 시드 버전, UTC 시각)이 들어 있습니다.

- 비밀번호는 해시만 포함됩니다(평문 없음). `meta` 테이블에는 세션 비밀키가 들어 있으므로 백업 파일은 비공개로 보관하세요.
- 학생 1인 단위 데이터가 필요하면 앱의 **연구용 CSV 내보내기**(`/export/research.csv`, `/export/tests.csv`)를 사용하세요. 사용자 코드는 익명 식별자(해시 앞 10자)이며 비밀번호·이름은 포함하지 않습니다.

## 복구

```bash
# 빈 DB이거나 신규 환경일 때
python scripts/restore.py backups/wordbank-backup-XXXX.zip

# 기존 데이터를 지우고 복구(파괴적, 확인 후에만)
python scripts/restore.py backups/wordbank-backup-XXXX.zip --force
```

`--force`는 모든 애플리케이션 테이블을 비운 뒤 백업을 다시 적재합니다. 운영 DB를 복구하기 전에 먼저 새 백업을 만들어 두세요.

## 정기 백업 권장

1. 학기 중 주 1회 이상 `scripts/backup.py` 실행, zip 파일을 외부(개인 PC/클라우드)에 보관.
2. 과제 제출 전 1회 백업.
3. 시드 데이터(`data/seed/*.csv`)는 git 저장소에 포함되어 있으므로 소스 ZIP만으로도 기본 어휘는 재생성됩니다. 사용자 데이터는 DB 백업이 필요합니다.

## 무료 운영 가능 여부

- 현재 배포는 Manus 계정의 관리형 호스팅과 관리형 데이터베이스를 사용합니다. 별도 유료 외부 서비스(결제, 외부 DB 등)는 연결하지 않았습니다.
- 정확한 과금·한도는 계정의 요금제와 크레딧 정책에 따르므로, 무료 범위 여부는 Manus 계정의 대시보드(크레딧/사용량)에서 확인해야 합니다. 보장되지 않는 부분은 단정하지 않습니다.
- 비활성 시 컨테이너가 대기 상태로 전환될 수 있으며(온디맨드), 첫 요청에 지연이 생길 수 있습니다. 데이터는 DB에 있으므로 대기 후에도 유지됩니다.
