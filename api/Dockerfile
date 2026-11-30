# chatbridge: the answer core, the widget and the platform endpoints, on port 8030.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY pyproject.toml ./
COPY chatbridge ./chatbridge
RUN pip install . \
    && useradd --create-home --uid 10001 chatbridge \
    && mkdir /data && chown chatbridge /data
USER chatbridge

ENV CHATBRIDGE_DATABASE=/data/chatbridge.db
EXPOSE 8030
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8030/health', timeout=2)"

CMD ["uvicorn", "chatbridge.app:app", "--host", "0.0.0.0", "--port", "8030"]
