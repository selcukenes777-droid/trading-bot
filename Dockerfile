FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY tradebot ./tradebot
COPY config.example.yaml ./

# Run as a normal user, not root. state/ holds positions, journal and app settings.
RUN useradd --create-home --uid 1000 bot && mkdir -p /app/state && chown bot:bot /app/state
USER bot

EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s --start-period=30s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"

CMD ["python", "-m", "tradebot", "app", "--host", "0.0.0.0", "--port", "8080"]
