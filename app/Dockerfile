# Demo FastAPI app image (research.md R3). Built on-instance from user-data —
# no registry. Slim base keeps t3.micro boot fast.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /srv

# Install deps first for layer caching. requirements.txt includes test-only
# packages (pytest/httpx); harmless in the image and keeps a single manifest.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Package layout: import path is `app.main:app`, so copy sources under /srv/app.
COPY __init__.py main.py chaos.py logging_config.py ./app/

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
