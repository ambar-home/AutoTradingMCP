FROM node:22-bookworm-slim AS tools
WORKDIR /opt/tools
COPY package.json package-lock.json ./
# Disabled search dependency from package.json: "tavily-mcp": "0.2.22".
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GRADIO_ANALYTICS_ENABLED=False \
    GRADIO_SERVER_NAME=0.0.0.0 \
    GRADIO_SERVER_PORT=7860 \
    MCP_PREINSTALLED=1 \
    PATH="/opt/tools/node_modules/.bin:${PATH}:/opt/fetch/bin"

# Keep the Fetch tool's MCP dependencies separate from the trading SDK.
RUN python -m venv /opt/fetch \
    && /opt/fetch/bin/pip install --no-cache-dir mcp-server-fetch==2026.12.25
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && python -m pip check
COPY --from=tools /usr/local/bin/node /usr/local/bin/node
COPY --from=tools /opt/tools/node_modules /opt/tools/node_modules
COPY *.py ./
RUN useradd --create-home --uid 10001 paper \
    && mkdir -p /data/memory \
    && chown -R paper:paper /data

WORKDIR /data
USER paper
VOLUME ["/data"]
EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:7860/config', timeout=3).close()"]
CMD ["python", "/app/docker_start.py"]
