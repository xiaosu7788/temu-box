FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# 版本号由 VERSION 文件提供，提交号由 CI 通过 --build-arg 传入（本地构建留空）
ARG GIT_SHA=""
ENV TEMUBOX_GIT_SHA=${GIT_SHA}

WORKDIR /app
COPY backend/requirements.txt /app/backend/requirements.txt
RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-noto-cjk fonts-dejavu-core libreoffice-writer \
    && rm -rf /var/lib/apt/lists/* \
    && pip install -r /app/backend/requirements.txt

COPY backend /app/backend
COPY shared /app/shared
COPY VERSION /app/VERSION
COPY CHANGELOG.md /app/CHANGELOG.md
RUN mkdir -p /app/data/inventories /app/data/tasks /app/data/activities /app/data/logs /app/data/pdf_jobs /app/data/images/results /app/data/images/uploads

WORKDIR /app/backend
EXPOSE 8089
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8089 --workers 1"]
