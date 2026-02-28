FROM python:3.11-slim

WORKDIR /app

# System libs for audio (numpy, noisereduce) and C extensions
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libgomp1 \
  && rm -rf /var/lib/apt/lists/*

COPY requirements.txt pyproject.toml README.md ./
COPY ai_hotel_concierge/ ./ai_hotel_concierge/

RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir -e .

COPY . .

EXPOSE 8000

CMD ["sh", "-c", "uvicorn server:app --host 0.0.0.0 --port ${SERVER_PORT:-8000}"]
