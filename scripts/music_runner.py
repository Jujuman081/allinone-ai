#!/usr/bin/env python3
"""MusicGen runner for AIO Hub (v2.9). Only Meta's official repos can be downloaded or loaded.
usage: music_runner.py download REPO MODELS_DIR | generate REPO MODELS_DIR OUT.wav SECONDS PROMPT"""
import os, sys

OFFICIAL = ("facebook/musicgen-small", "facebook/musicgen-medium")


def main(a):
    if len(a) < 3 or a[0] not in ("download", "generate"):
        print(__doc__)
        return 2
    repo, mdir = a[1], a[2]
    if repo not in OFFICIAL:
        print("refused: only official MusicGen repos are allowed:", ", ".join(OFFICIAL), file=sys.stderr)
        return 3
    local = os.path.join(mdir, repo.replace("/", "--"))
    if a[0] == "download":
        from huggingface_hub import snapshot_download
        snapshot_download(repo, local_dir=local, allow_patterns=["*.json", "*.safetensors", "*.model", "*.txt"])
        return 0
    out, secs, prompt = a[3], float(a[4]), a[5]
    import torch, scipy.io.wavfile as wf  # noqa: E401
    from transformers import AutoProcessor, MusicgenForConditionalGeneration
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    proc = AutoProcessor.from_pretrained(local)
    model = MusicgenForConditionalGeneration.from_pretrained(local, torch_dtype=torch.float32).to(dev)
    inp = proc(text=[prompt], padding=True, return_tensors="pt").to(dev)
    audio = model.generate(**inp, do_sample=True, guidance_scale=3.0, max_new_tokens=int(secs * 50))
    sr = model.config.audio_encoder.sampling_rate
    wf.write(out, sr, audio[0, 0].cpu().numpy())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
