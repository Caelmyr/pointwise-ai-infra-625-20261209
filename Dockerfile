FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /relay
COPY prefixrelay ./prefixrelay
COPY tests ./tests
COPY docs ./docs
COPY sample_data ./sample_data
COPY requirements.txt README.md ./
ENTRYPOINT ["python", "-B", "-m", "prefixrelay"]
