#!/usr/bin/env python3
"""AIO Hub Drama Video runner (v2.6). Runs in its own process with runtime/videolibs on PYTHONPATH (torch + diffusers).
  video_runner.py download REPO [TE_REPO] CACHE      -> fetch the official diffusers files (no other repos are accepted)
  video_runner.py generate SPEC.json                 -> one clip per scene; JSON progress lines on stdout
Memory plan: the text encoder runs first on the CPU (bf16) for every scene, then is freed; only then are the video transformer
and VAE loaded with the offload mode chosen by aiohub.videogen.calc (gpu | gpu-fp8 | model-offload | sequential-offload | cpu).
Built by JUJUMAN."""
import gc, json, os, sys

OFFICIAL = {"Lightricks/LTX-Video-0.9.5", "Wan-AI/Wan2.1-T2V-1.3B-Diffusers", "Wan-AI/Wan2.2-TI2V-5B-Diffusers",
            "Wan-AI/Wan2.1-T2V-14B-Diffusers", "Wan-AI/Wan2.2-T2V-A14B-Diffusers"}


def say(**k):
    print(json.dumps(k), flush=True)


def download(repo, te_repo, cache):
    from huggingface_hub import snapshot_download
    for r in (repo, te_repo):
        if r and r not in OFFICIAL:
            raise SystemExit("refused: not an official upstream video repo: " + r)
    pats = ["model_index.json", "scheduler/*", "tokenizer/*", "transformer*/*", "vae/*"] + ([] if te_repo else ["text_encoder/*"])
    say(stage="download", repo=repo)
    snapshot_download(repo, cache_dir=cache, allow_patterns=pats)
    if te_repo:
        say(stage="download", repo=te_repo, part="text_encoder")
        snapshot_download(te_repo, cache_dir=cache, allow_patterns=["text_encoder/*", "tokenizer/*"])
    say(stage="done")


def generate(spec_path):
    import torch
    import diffusers
    from diffusers.utils import export_to_video
    s = json.load(open(spec_path))
    if s["repo"] not in OFFICIAL:
        raise SystemExit("refused: not an official upstream video repo")
    cuda = torch.cuda.is_available()
    mode = s["mode"] if cuda or s["mode"] == "cpu" else "cpu"
    dt = {"fp32": torch.float32, "bf16": torch.bfloat16, "fp8": torch.bfloat16}[s["precision"]]
    if mode == "cpu":
        dt = torch.bfloat16
    Pipe = getattr(diffusers, s["pipeline"])
    I2V = getattr(diffusers, s["i2v"], None) if s.get("i2v") else None     # official image-to-video pipeline of the same repo
    kw = {"cache_dir": s["cache"]}
    # 1) text encoder only (CPU, bf16), encode all scenes, free it
    te_src = s.get("te_repo") or s["repo"]
    tp = Pipe.from_pretrained(s["repo"], transformer=None, vae=None, torch_dtype=torch.bfloat16, **kw) if not s.get("te_repo") else None
    if tp is None:
        from transformers import AutoTokenizer, UMT5EncoderModel
        tok = AutoTokenizer.from_pretrained(te_src, subfolder="tokenizer", **kw)
        te = UMT5EncoderModel.from_pretrained(te_src, subfolder="text_encoder", torch_dtype=torch.bfloat16, **kw)
        tp = Pipe.from_pretrained(s["repo"], transformer=None, vae=None, text_encoder=te, tokenizer=tok, torch_dtype=torch.bfloat16, **kw)
    embeds = []
    with torch.no_grad():
        for i, sc in enumerate(s["scenes"]):
            say(stage="encode", scene=i + 1, of=len(s["scenes"]))
            e = tp.encode_prompt(prompt=sc["prompt"], negative_prompt=s["negative"], do_classifier_free_guidance=True, device="cpu")
            embeds.append(e)
    del tp
    gc.collect()
    # 2) video model
    pipe = None
    if I2V is not None and any(sc.get("image") for sc in s["scenes"]):
        try:
            pipe = I2V.from_pretrained(s["repo"], text_encoder=None, tokenizer=None, torch_dtype=dt, **kw)
        except Exception as e:      # fall back to text-to-video, keep going
            say(stage="warn", msg="image-to-video unavailable, using text-to-video: " + str(e)[:160])
            pipe = None
    i2v = pipe is not None
    if pipe is None:
        pipe = Pipe.from_pretrained(s["repo"], text_encoder=None, tokenizer=None, torch_dtype=dt, **kw)
    if s["precision"] == "fp8" and hasattr(pipe.transformer, "enable_layerwise_casting"):
        pipe.transformer.enable_layerwise_casting(storage_dtype=torch.float8_e4m3fn, compute_dtype=dt)
    if mode in ("gpu", "gpu-fp8"):
        pipe.to("cuda")
    elif mode == "model-offload":
        pipe.enable_model_cpu_offload()
    elif mode == "sequential-offload":
        pipe.enable_sequential_cpu_offload()
    if hasattr(pipe.vae, "enable_tiling"):
        pipe.vae.enable_tiling()
    dev = "cuda" if mode != "cpu" else "cpu"
    for i, (sc, e) in enumerate(zip(s["scenes"], embeds)):
        say(stage="generate", scene=i + 1, of=len(s["scenes"]), mode=mode)
        g = torch.Generator(device="cpu").manual_seed(int(sc.get("seed", s["seed"])))
        args = dict(width=s["w"], height=s["h"], num_frames=s["frames"], num_inference_steps=s["steps"], guidance_scale=s["guidance"], generator=g)
        if len(e) == 4:      # LTX: embeds + attention masks
            args.update(prompt_embeds=e[0].to(dev, dt), prompt_attention_mask=e[1].to(dev), negative_prompt_embeds=e[2].to(dev, dt),
                        negative_prompt_attention_mask=e[3].to(dev))
        else:                # Wan
            args.update(prompt_embeds=e[0].to(dev, dt), negative_prompt_embeds=e[1].to(dev, dt))
        if i2v and sc.get("image"):
            from diffusers.utils import load_image
            args["image"] = load_image(sc["image"]).resize((s["w"], s["h"]))
        with torch.no_grad():
            frames = pipe(**args).frames[0]
        export_to_video(frames, sc["out"], fps=s["fps"])
        say(stage="clip", scene=i + 1, out=os.path.basename(sc["out"]))
    say(stage="done")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "download":
        a = sys.argv[2:]
        download(a[0], a[1] if len(a) == 3 else None, a[-1])
    elif len(sys.argv) == 3 and sys.argv[1] == "generate":
        generate(sys.argv[2])
    else:
        print(__doc__)
        sys.exit(2)
