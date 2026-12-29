FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

COPY docker-entrypoint.sh /usr/local/bin/
RUN groupadd --gid 10001 seedbox \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin seedbox \
    && mkdir -p /data/backups

EXPOSE 8000

ENTRYPOINT ["docker-entrypoint.sh"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
