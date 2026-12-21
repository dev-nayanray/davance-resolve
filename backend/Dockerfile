FROM python:3.12-slim

WORKDIR /app

# Install system deps for psycopg (libpq) and ffmpeg (for Phase 3 media engine).
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Install Python deps.
COPY pyproject.toml constraints.txt ./
RUN pip install --no-cache-dir -c constraints.txt -e .

# Copy the app.
COPY . .

EXPOSE 8000

# Keep-alive must outlast the frontend proxy, which drops idle connections after
# 5 s. With uvicorn's default, also 5 s, requests hit closing connections (HTTP 500).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-keep-alive", "75"]
