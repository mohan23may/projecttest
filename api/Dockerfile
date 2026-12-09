FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
# Alembic migrations: `alembic upgrade head` (the console-db-migrate pre-sync Job, deploy/components/console).
COPY alembic.ini ./
COPY migrations ./migrations
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
