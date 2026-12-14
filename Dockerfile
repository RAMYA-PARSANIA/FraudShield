FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    OMP_NUM_THREADS=1 \
    MODEL_PATH=/app/artifacts/model.joblib

WORKDIR /app
RUN useradd --system --uid 10001 --no-create-home app

COPY requirements.txt .
# pip and setuptools are only needed to install; removing them shrinks the attack surface
RUN pip install -r requirements.txt \
 && pip uninstall -y setuptools pip

COPY ml/ ml/
COPY app/ app/
# trained and quality-gated by the pipeline before the image is built
COPY artifacts/model.joblib artifacts/metrics.json artifacts/

ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}
LABEL org.opencontainers.image.title="fraudshield-api" \
      org.opencontainers.image.version="${APP_VERSION}"

USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=2)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--timeout-graceful-shutdown", "20"]
