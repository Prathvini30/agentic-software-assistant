FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/opt/harness \
    HOME=/tmp

RUN pip install numpy==2.1.3 pandas==2.2.3 openpyxl==3.1.5

# The harness is baked into the image so uploaded data cannot replace it.
COPY app/analysis/profiler.py /opt/harness/profiler.py
COPY app/analysis/container_entry.py /opt/harness/container_entry.py

WORKDIR /tmp