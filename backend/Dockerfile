FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && addgroup --system relay && adduser --system --ingroup relay relay \
    && mkdir /data && chown relay:relay /data
COPY ytrelay ./ytrelay
USER relay
EXPOSE 8000
CMD ["uvicorn", "ytrelay.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-proxy-headers"]
