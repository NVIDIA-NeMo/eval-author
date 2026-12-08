FROM python:3.12-slim

RUN apt-get -o Acquire::Retries=3 update && \
    apt-get -o Acquire::Retries=3 install -y --no-install-recommends bash curl git jq ripgrep && \
    rm -rf /var/lib/apt/lists/*
RUN python -m pip install --no-cache-dir PyYAML==6.0.3
RUN mkdir -p /workspace/output /logs/verifier /logs/agent
WORKDIR /workspace
