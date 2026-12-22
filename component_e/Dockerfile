FROM python:3.12-slim
WORKDIR /app
RUN mkdir /data && chown 10001:10001 /data
COPY *.py /app/component_e/
ENV COMPONENT_E_DB=/data/runs.sqlite3 COMPONENT_E_BIND=0.0.0.0 PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
VOLUME ["/data"]
HEALTHCHECK --interval=15s --timeout=4s CMD ["python","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/ready',timeout=3)"]
CMD ["python","-m","component_e.service"]
