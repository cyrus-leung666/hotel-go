FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY data ./data
COPY scenarios ./scenarios
COPY docs ./docs
COPY briefs ./briefs

RUN pip install --no-cache-dir . && mkdir -p data

EXPOSE 8000

CMD ["uvicorn", "stay_agent.web.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
