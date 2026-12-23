FROM python:3.12-slim
WORKDIR /opt/vehicle-bridge
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes -r requirements.txt && useradd -u 10001 -m bridge
COPY app/ ./app/
# Supervisor mounts /data as root. Start with minimal initial permission changes, then drop privileges.
COPY run.sh /run-bridge.sh
RUN chmod 0755 /run-bridge.sh
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
CMD ["/run-bridge.sh"]
