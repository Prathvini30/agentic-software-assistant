FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/opt/harness \
    HOME=/tmp \
    MPLBACKEND=Agg \
    OPENBLAS_NUM_THREADS=1 \
    OMP_NUM_THREADS=1 \
    MKL_NUM_THREADS=1

RUN pip install numpy==2.1.3 pandas==2.2.3 openpyxl==3.1.5 matplotlib==3.9.2

# Build matplotlib's font cache once, here; the harness copies it into the writable /tmp at run time.
RUN MPLCONFIGDIR=/opt/mpl_cache python -c "import matplotlib.pyplot"

# The harness is baked into the image so uploaded data and analysis code cannot replace it.
COPY app/analysis/policy.py /opt/harness/policy.py
COPY app/analysis/profiler.py /opt/harness/profiler.py
COPY app/analysis/container_entry.py /opt/harness/container_entry.py
COPY app/analysis/harness.py /opt/harness/harness.py
COPY app/analysis/child.py /opt/harness/child.py

WORKDIR /tmp