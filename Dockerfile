FROM python:3.11-slim

# System deps needed to build dlib (used by face_recognition)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    cmake \
    libopenblas-dev \
    liblapack-dev \
    libx11-dev \
    libgtk-3-dev \
    libboost-python-dev \
    libboost-all-dev \
    wget \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /app/drive_cache /app/instance

ENV PORT=10000
EXPOSE 10000

CMD ["gunicorn", "-w", "2", "-k", "gthread", "--threads", "4", "-t", "300", "-b", "0.0.0.0:10000", "app:app"]
