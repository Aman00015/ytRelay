FROM node:22-alpine AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data FRONTEND_DIR=/app/frontend
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && addgroup --system relay && adduser --system --ingroup relay relay
COPY backend/ytrelay ./ytrelay
COPY --from=frontend /build/dist ./frontend
EXPOSE 10000
CMD ["sh", "-c", "install -d -m 0750 -o relay -g relay -- \"$DATA_DIR\" && exec setpriv --reuid relay --regid relay --init-groups uvicorn ytrelay.main:app --host 0.0.0.0 --port \"${PORT:-10000}\" --workers 1 --timeout-graceful-shutdown 15 --no-access-log --no-proxy-headers"]
