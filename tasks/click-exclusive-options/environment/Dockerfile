# Environment for task "click-exclusive-options": click checked out at the recorded base commit.
FROM python:3.12-slim

# git is needed for checkout/patching; "less" is needed by click's pager tests.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git less ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

RUN git clone --quiet https://github.com/pallets/click . \
    && git checkout --quiet --detach cf19179e8e2fd54c601378cec9e0d21bb12b6fb1 \
    && git remote remove origin \
    && git config user.email "specforge@example.com" \
    && git config user.name "SpecForge" \
    && git checkout --quiet -b task-base

RUN pip install --no-cache-dir -e . pytest
