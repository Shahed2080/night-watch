FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install dependencies first so the layer is cached.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY tests ./tests
COPY fixtures ./fixtures
COPY pytest.ini ./
COPY README.md ./

# Run as a non-root user.
RUN useradd --create-home --shell /bin/bash nightwatch \
    && chown -R nightwatch:nightwatch /app
USER nightwatch

EXPOSE 8000

# A single worker keeps session state consistent - session state lives in
# process memory, so multiple workers would each see only part of the world.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
