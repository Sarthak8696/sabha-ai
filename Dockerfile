FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY pyproject.toml README.md requirements-web.txt ./
COPY sabha/ ./sabha/
RUN python -m pip install --no-cache-dir -r requirements-web.txt

CMD ["sh", "-c", "exec python -m uvicorn sabha.demo:app --host 0.0.0.0 --port ${PORT:-8000}"]
