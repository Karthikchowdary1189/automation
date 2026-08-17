FROM python:3.11-slim

WORKDIR /app

# Install dependencies first (layer caching)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source
COPY app/ ./app/

# SQLite database will live in /data (mount as volume or let Render persist)
ENV DATABASE_URL=sqlite+aiosqlite:////data/linkplease.db

# Create data directory
RUN mkdir -p /data

EXPOSE 8000

# Start with uvicorn; Render sets PORT env var
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
