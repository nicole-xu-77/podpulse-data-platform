# PodPulse pipeline image: Python 3.12 + the pipeline code and the committed input data.
FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY pipeline/ pipeline/
COPY data/ data/
COPY run_pipeline.sh .
RUN mkdir -p dashboard/data
RUN chmod +x run_pipeline.sh

# All generated files (bronze/silver/gold/quarantine/logs/reports) go to /app/output,
# which docker-compose mounts to ./output on the host.
ENV PODPULSE_WORKDIR=/app/output \
    DOMAIN_DIR=/app/data/domain \
    DUCKDB_PATH=/app/dashboard/data/podpulse.duckdb \
    PYTHONUNBUFFERED=1

CMD ["./run_pipeline.sh"]
