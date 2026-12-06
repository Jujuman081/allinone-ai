#!/usr/bin/env bash
# Install AirLLM into $AIO_HOME/airllm-venv (optional engine for huge models on low RAM).
# AirLLM streams HF layers from disk — VERY slow (often tens of seconds per token).
# Needs: Python 3.10+, lots of disk for the HF checkpoint (70B fp16 ~140 GB), optional HF_TOKEN for gated repos.
set -euo pipefail
AIO_HOME="${AIO_HOME:-$HOME/.allinone-ai}"
VENV="$AIO_HOME/airllm-venv"
PY="${AIO_AIRLLM_PYTHON:-python3}"
mkdir -p "$AIO_HOME"
if [ ! -x "$VENV/bin/python" ]; then
  echo "== creating AirLLM venv at $VENV =="
  "$PY" -m venv "$VENV"
fi
# shellcheck disable=SC1091
. "$VENV/bin/activate"
pip install -U pip wheel setuptools >/dev/null
# torch: prefer existing CUDA wheel if user has GPU; else CPU. AirLLM works on CPU but is even slower.
if ! python -c "import torch" 2>/dev/null; then
  echo "== installing torch (CPU wheel; replace with CUDA build yourself if you have a GPU) =="
  pip install --extra-index-url https://download.pytorch.org/whl/cpu torch
fi
echo "== installing airllm + openai-server deps =="
pip install "airllm>=2.8" transformers accelerate safetensors sentencepiece protobuf
# tiny HTTP stack for the OpenAI-compatible shim
pip install "uvicorn" "fastapi" "pydantic>=2"
python -c "from airllm import AutoModel; print('airllm import OK')"
echo "AirLLM ready in $VENV"
echo "Set HF_TOKEN in the environment if the model repo is gated (e.g. meta-llama/*)."
