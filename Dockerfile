FROM python:3.11-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# System libs required by daily-python's native WebRTC audio stack and other C extensions
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libgomp1 \
    libpulse0 \
    libasound2 \
  && rm -rf /var/lib/apt/lists/*

COPY requirements.txt pyproject.toml README.md ./
COPY ai_hotel_concierge/ ./ai_hotel_concierge/

RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir -e .

COPY . .

EXPOSE 8080

CMD ["sh", "-c", "uvicorn server:app --host 0.0.0.0 --port ${PORT:-8080}"]
