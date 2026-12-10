FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APEX_DB_PATH=/data/apex_stats.db
WORKDIR /app

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt

RUN groupadd --gid 10001 tracker \
    && useradd --uid 10001 --gid tracker --no-create-home tracker \
    && install -d -o tracker -g tracker -m 0750 /data

COPY database.py dashboard_data.py main.py web.py ./
COPY dynamodb_history.py lambda_collector.py ./
COPY static/ ./static/
COPY scripts/import_snapshot.py ./scripts/

USER 10001:10001
CMD ["python", "-m", "uvicorn", "web:app", "--host", "0.0.0.0", "--port", "8000"]
