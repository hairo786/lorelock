FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    PYTHONIOENCODING=utf-8

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN useradd --create-home --shell /bin/bash lorelock \
    && mkdir -p /data /app/data /app/raw /app/work /app/library \
    && chown -R lorelock:lorelock /app /data

USER lorelock

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=8s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:8765/api/health', timeout=3)" \
    || python -c "import ssl, urllib.request as u; u.build_opener(u.ProxyHandler({}), u.HTTPSHandler(context=ssl._create_unverified_context())).open('https://127.0.0.1:8765/api/health', timeout=3)" \
    || exit 1

CMD ["python", "-m", "src.cli", "serve", "--host", "0.0.0.0", "--port", "8765", "--require-auth"]
