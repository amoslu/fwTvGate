FROM node:20-alpine AS web
WORKDIR /src/admin-web
COPY admin-web/package*.json ./
RUN npm ci
COPY admin-web/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY pyproject.toml ./
COPY app ./app
RUN pip install --no-cache-dir .
COPY --from=web /src/admin-web/dist ./admin-web/dist
ENV FWTGATE_PORT=8080 FWTGATE_WEB_DIR=/app/admin-web/dist
EXPOSE 8080
CMD ["sh", "-c", "exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port ${FWTGATE_PORT}"]
