# ONE STUDIO - QS BoQ Service
FROM python:3.12-slim
LABEL org.opencontainers.image.title="ONE STUDIO QS BoQ pricing service"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    JOBS_DIR=/data/boq-jobs RATE_LIBRARY_DIR=/data/rate-library KNOWLEDGE_DIR=/data/qs-knowledge AGENT_PROVIDER=none
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
RUN useradd -r -u 10001 qs && mkdir -p /data/boq-jobs /data/rate-library /data/qs-knowledge && chown -R qs /data
USER qs
EXPOSE 8091
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8091/health')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8091", "--workers", "2"]
