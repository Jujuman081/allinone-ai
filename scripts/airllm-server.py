#!/usr/bin/env python3
"""OpenAI-compatible HTTP shim around AirLLM (optional engine).

Binds to 127.0.0.1 only. Streams HF model layers from disk — expect tens of seconds
per token on low-spec machines. Guardrails live in the OpenClaw persona, not here.

Env:
  AIO_AIRLLM_MODEL   HF repo id or local path (default: meta-llama/Llama-3.3-70B-Instruct)
  AIO_AIRLLM_PORT    listen port (default 8765)
  AIO_AIRLLM_HOST    bind host (default 127.0.0.1)
  AIO_AIRLLM_MAX_NEW default max_new_tokens (default 256)
  AIO_AIRLLM_SHARDS  optional directory for layer shards
  HF_TOKEN / HUGGING_FACE_HUB_TOKEN  for gated repos
"""
from __future__ import annotations

import os
import time
import uuid
from typing import Any, List, Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
import uvicorn

MODEL_ID = os.environ.get("AIO_AIRLLM_MODEL", "meta-llama/Llama-3.3-70B-Instruct")
HOST = os.environ.get("AIO_AIRLLM_HOST", "127.0.0.1")
PORT = int(os.environ.get("AIO_AIRLLM_PORT", "8765"))
MAX_NEW = int(os.environ.get("AIO_AIRLLM_MAX_NEW", "256"))
SHARDS = os.environ.get("AIO_AIRLLM_SHARDS") or None
MAX_LENGTH = int(os.environ.get("AIO_AIRLLM_MAX_LENGTH", "2048"))

app = FastAPI(title="All-in-One AI — AirLLM shim", version="0.1.0")
_model = None


def get_model():
    global _model
    if _model is not None:
        return _model
    from airllm import AutoModel

    kwargs = {}
    if SHARDS:
        kwargs["layer_shards_saving_path"] = SHARDS
    # AirLLM AutoModel.from_pretrained — first call splits the HF checkpoint to disk
    _model = AutoModel.from_pretrained(MODEL_ID, **kwargs)
    return _model


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    model: Optional[str] = None
    messages: List[ChatMessage]
    max_tokens: Optional[int] = None
    temperature: Optional[float] = None
    stream: Optional[bool] = False


@app.get("/health")
def health():
    return {"ok": True, "engine": "airllm", "model": MODEL_ID, "loaded": _model is not None}


@app.get("/v1/models")
def list_models():
    return {
        "object": "list",
        "data": [{"id": MODEL_ID, "object": "model", "owned_by": "airllm"}],
    }


@app.post("/v1/chat/completions")
def chat(req: ChatRequest):
    if req.stream:
        raise HTTPException(400, "streaming not supported by this AirLLM shim")
    # Build a plain prompt from messages (system + user turns)
    parts: List[str] = []
    for m in req.messages:
        parts.append(f"{m.role}: {m.content}")
    parts.append("assistant:")
    prompt = "\n".join(parts)
    try:
        model = get_model()
    except Exception as e:  # noqa: BLE001 — surface load errors to the client
        raise HTTPException(503, f"AirLLM failed to load {MODEL_ID}: {e}") from e

    max_new = req.max_tokens or MAX_NEW
    t0 = time.time()
    try:
        input_tokens = model.tokenizer(
            [prompt],
            return_tensors="pt",
            return_attention_mask=False,
            truncation=True,
            max_length=MAX_LENGTH,
            padding=False,
        )
        generation_output = model.generate(
            input_tokens["input_ids"].cuda()
            if hasattr(model, "device") and str(getattr(model, "device", "")).startswith("cuda")
            else input_tokens["input_ids"].to(getattr(model, "device", "cpu")),
            max_new_tokens=max_new,
            use_cache=True,
            return_dict_in_generate=True,
        )
        text = model.tokenizer.decode(generation_output.sequences[0], skip_special_tokens=True)
        # Strip the echoed prompt if present
        if text.startswith(prompt):
            text = text[len(prompt) :].lstrip()
        elif "assistant:" in text:
            text = text.split("assistant:")[-1].strip()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"AirLLM generate failed: {e}") from e

    elapsed = time.time() - t0
    cid = "chatcmpl-" + uuid.uuid4().hex[:24]
    return {
        "id": cid,
        "object": "chat.completion",
        "created": int(time.time()),
        "model": req.model or MODEL_ID,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": -1, "completion_tokens": -1, "total_tokens": -1},
        "aio_airllm": {"elapsed_sec": round(elapsed, 2), "note": "layer-streaming; expect slow tokens"},
    }


def main():
    # Lazy-load on first request so `aio start` comes up even before HF download finishes.
    print(f"AirLLM OpenAI shim on http://{HOST}:{PORT}/v1  model={MODEL_ID}", flush=True)
    print("WARNING: AirLLM is intentionally slow on low-RAM machines (tens of sec/token).", flush=True)
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")


if __name__ == "__main__":
    main()
