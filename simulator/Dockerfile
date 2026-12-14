# Build from the repository root: docker build -f simulator/Dockerfile .
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
RUN useradd --system --uid 10001 --no-create-home app

COPY simulator/requirements.txt .
# pip and setuptools are only needed to install; removing them shrinks the attack surface
RUN pip install -r requirements.txt \
 && pip uninstall -y setuptools pip

# the simulator reuses the transaction generator from the ML package
COPY ml/__init__.py ml/config.py ml/config.yaml ml/features.py ml/generate_data.py ml/
COPY simulator/ simulator/

USER app
CMD ["python", "-m", "simulator.simulator"]
