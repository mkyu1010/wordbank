FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=3000

WORKDIR /app

# WordBank needs only Flask; gunicorn serves it in production.
RUN pip install --no-cache-dir "Flask>=3.0,<4" "gunicorn==23.0.0"

COPY . .

EXPOSE 3000

# Single worker: the app uses SQLite. --timeout 0: no request time limit.
CMD ["sh", "-c", "gunicorn --workers 1 --threads 8 --timeout 0 --access-logfile - --bind 0.0.0.0:${PORT:-3000} wsgi:app"]
