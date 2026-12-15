# The first stage only works out which commit this build is from. It sees the
# whole checkout (including .git), and nothing from it but one small file is kept.
FROM python:3.12-slim AS meta
ARG GIT_COMMIT=""
COPY . /src
RUN cd /src && python -c "import app; print(app.COMMIT)" > /COMMIT

FROM python:3.12-slim
WORKDIR /app
RUN mkdir /data && chown 10001:10001 /data
COPY app.py places.json VERSION ./
COPY --from=meta /COMMIT ./COMMIT
COPY web ./web
USER 10001:10001
ENV DATA_DIR=/data PORT=8080 PYTHONUNBUFFERED=1
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s CMD ["python","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2)"]
CMD ["python","app.py"]
