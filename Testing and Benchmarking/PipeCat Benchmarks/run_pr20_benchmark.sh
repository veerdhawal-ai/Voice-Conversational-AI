#!/usr/bin/env bash
# Reproduce one conversation of kwindla/aiewf-eval PR #20 (Nova 2.5 Sonic, prompt-optimized).
# Run from "PipeCat Benchmarks/". Needs: uv, AWS credentials (Bedrock access to amazon.nova-2-5-sonic).
# Judging additionally needs ANTHROPIC_API_KEY (Opus 5.5 judge): uv run multi-turn-eval judge <run dir>
set -euo pipefail
[ -d aiewf-eval ] || git clone https://github.com/kwindla/aiewf-eval.git
cd aiewf-eval
git fetch origin pull/20/head:pr-20 && git checkout pr-20   # PR head: dce15b0
unset VIRTUAL_ENV
uv sync
export AWS_REGION="${AWS_REGION:-us-east-1}"
MTE_NOVA_KB_CONTEXT_ROLE=user MTE_ENABLE_RECOVERY=0 MTE_DEDUPE_TOOL_CALLS=1 MTE_TOOL_RESULT_RUN_LLM=0 \
  uv run multi-turn-eval run aiwf_medium_context_speech_nova_sonic_optimized \
  --model amazon.nova-2-5-sonic --pipeline nova-sonic

# Waveform latency and turn-taking for the newest run. Silero VAD downloads via torch.hub; the python.org
# Python build has no CA bundle, so point it at certifi's (verification stays on).
RUN_DIR=$(ls -dt runs/aiwf_medium_context_speech_nova_sonic_optimized/*amazon.nova-2-5-sonic* | head -1)
SSL_CERT_FILE="$(uv run python -c 'import certifi; print(certifi.where())')" \
  uv run python scripts/analyze_turn_metrics.py "$RUN_DIR"
