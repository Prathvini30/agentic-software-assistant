FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/tmp

RUN pip install pytest==8.4.2

# The test harness is baked into the image so generated code cannot replace it.
COPY runner.py /opt/harness/runner.py

WORKDIR /work