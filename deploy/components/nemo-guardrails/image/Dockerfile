# NeMo Guardrails server for the AI gateway's rails (deploy/components/nemo-guardrails). NVIDIA publishes no OSS
# server image or Helm chart, so CI builds this one from the pinned PyPI release (Apache-2.0) and pushes it to Harbor
# as harbor.platform.example/inference/nemo-guardrails:0.25.0 (.github/workflows/ci.yml builds and scans it in the
# `images` job; .github/workflows/deploy.yml pushes it).
#
# Entry point as in the upstream Dockerfile at tag v0.25.0 (ENTRYPOINT ["nemoguardrails"], CMD ["server", ...]) but
# WITHOUT --verbose: verbose mode logs prompts ("detailed logs including prompts", nemoguardrails/cli), and the
# platform never stores or logs prompts or outputs (CLAUDE.md rule 7). The chat UI is off.
FROM python:3.12-slim

ARG NEMOGUARDRAILS_VERSION=0.25.0
RUN pip install --no-cache-dir "nemoguardrails[server]==${NEMOGUARDRAILS_VERSION}" \
    && nemoguardrails --help >/dev/null \
    && useradd --uid 10001 --create-home guardrails

ENV NEMO_GUARDRAILS_NO_USAGE_STATS=1 \
    NEMO_GUARDRAILS_DISABLE_CHAT_UI=true \
    PYTHONUNBUFFERED=1
USER 10001
WORKDIR /home/guardrails
EXPOSE 8000
ENTRYPOINT ["nemoguardrails"]
CMD ["server", "--config=/config", "--port=8000", "--disable-chat-ui"]
