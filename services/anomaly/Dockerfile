FROM python:3.11-slim

WORKDIR /app
ENV PYTHONPATH=/app
RUN addgroup --system app && adduser --system --ingroup app app

COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY tests ./tests
RUN mkdir -p /app/models/anomaly && chown -R app:app /app

USER app

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
