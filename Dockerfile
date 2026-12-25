FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
COPY clients/requirements.txt clients-requirements.txt
RUN pip install --no-cache-dir -r requirements.txt -r clients-requirements.txt
COPY alembic.ini openapi.json ./
COPY migrations migrations
COPY recipes recipes
COPY samples samples
COPY api api
COPY worker worker
COPY shared shared
COPY clients clients
COPY integrations integrations
COPY tests tests
RUN mkdir -p /var/lib/openclay && chown 10001 /var/lib/openclay && chmod 700 /var/lib/openclay
USER 10001
CMD ["python", "-m", "worker"]
