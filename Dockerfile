FROM python:3.13-slim AS build
WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates && rm -rf /var/lib/apt/lists/*
COPY scripts/install-kosit.sh .
RUN sh install-kosit.sh /opt/kosit
COPY pyproject.toml README.md LICENSE NOTICE ./
COPY src ./src
RUN pip install --no-cache-dir --prefix=/install .

FROM python:3.13-slim
LABEL org.opencontainers.image.title="magento-erechnung-mcp" \
      org.opencontainers.image.description="XRechnung (UBL/CII) from Magento 2 invoices and credit memos via MCP" \
      org.opencontainers.image.source="https://github.com/DASTA-GmbH/magento-erechnung-mcp" \
      org.opencontainers.image.url="https://www.dasta-gmbh.de/" \
      org.opencontainers.image.vendor="DASTA GmbH" \
      org.opencontainers.image.licenses="Apache-2.0" \
      io.modelcontextprotocol.server.name="io.github.DASTA-GmbH/magento-erechnung-mcp"
RUN apt-get update && apt-get install -y --no-install-recommends default-jre-headless \
    && rm -rf /var/lib/apt/lists/* && mkdir /out && chown 10001:10001 /out
COPY --from=build /install/ /usr/local/
COPY --from=build /opt/kosit /opt/kosit
ENV KOSIT_HOME=/opt/kosit OUTPUT_DIR=/out PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
ENTRYPOINT ["magento-erechnung-mcp"]
