FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY config ./config
COPY scripts ./scripts
RUN mkdir -p /srv/data && useradd -r -u 10001 svc && chown -R svc /srv
USER svc

EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('TS_PORT','8080'))"
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${TS_PORT:-8080} --no-access-log"]
