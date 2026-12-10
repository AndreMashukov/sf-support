FROM python:3.12-slim

ARG HELP_SOURCE_SHA
ENV HELP_SOURCE_SHA=$HELP_SOURCE_SHA

WORKDIR /app
COPY pyproject.toml README.md ./
COPY app ./app
COPY seed ./seed

RUN pip install --no-cache-dir .

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
