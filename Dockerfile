FROM python:3.11-slim

# dlib-bin ships prebuilt wheels, so we only need lightweight runtime libs
# (no compiler/cmake/boost needed anymore - this is what was blowing past 8GB RAM)
RUN apt-get update && apt-get install -y --no-install-recommends \
    libopenblas0 \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir --retries 10 --timeout 100 -r requirements.txt && \
    pip install --no-cache-dir --no-deps face_recognition==1.3.0

COPY . .

RUN mkdir -p /app/drive_cache /app/instance

ENV PORT=10000
EXPOSE 10000

CMD ["gunicorn", "-w", "1", "-k", "gthread", "--threads", "3", "-t", "300", "--max-requests", "200", "--max-requests-jitter", "20", "-b", "0.0.0.0:10000", "app:app"]
