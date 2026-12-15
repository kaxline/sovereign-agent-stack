# Email alias MCP: makes and manages SimpleLogin or addy.io aliases. Holds no
# credentials; each request carries its account in X-Alias-* headers. See
# docs/email-aliases.md.
FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY alias_api.py server.py ./

ENV MCP_HOST=0.0.0.0
ENV MCP_PORT=8080
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

EXPOSE 8080

CMD ["python", "server.py"]
