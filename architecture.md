# WordBank — Architecture

## 요청
사용자가 제공한 WordBank_v0.1 소스(Flask + SQLite MVP)를 **한 줄도 수정하지 않고** 웹에 배포한다.

## 구성
- 애플리케이션: 원본 그대로의 `app.py`, `database.py`, `algorithms/`, `templates/`, `static/`, `data/starter.csv`.
  파일은 `diff -r`로 원본 zip과 동일함을 확인한다.
- `wsgi.py`: 원본 앱을 import하는 얇은 배포 래퍼. 세션 쿠키를 `SameSite=None; Secure`로 설정(Manus Preview의 크로스 사이트 iframe 및 HTTPS 배포 사이트에서 로그인 유지), `/manus-routes.json` 라우트 매니페스트 제공, `0.0.0.0:$PORT`로 실행.
- 개발 서버: `python wsgi.py` (runtime port 3000, platform dev-commands로 관리).
- 배포: `Dockerfile` (python:3.12-slim + Flask + gunicorn, worker 1 / threads 8 / timeout 0), healthPath `/auth` (비로그인 200 응답).
- 데이터: 앱이 실행 시 `data/wordbank.sqlite3`와 `data/.secret`를 생성 (git에는 포함하지 않음). 원본 코드 그대로이므로 DB는 컨테이너 파일 시스템에 저장된다.

## 디자인
원본 `static/style.css`와 템플릿을 그대로 사용한다. 디자인 변경 없음.
