"""Scan & OCR agent (v2.9): photos, screenshots, scanned PDFs and receipts -> text (and receipt fields).
Backends in order: RapidOCR (ONNX, CPU, Apache-2.0, installed by the 'scan' add-on), the tesseract program if present, then the local
vision model. PDFs with a real text layer are read directly. Output is saved as .txt; receipt totals can be logged with the Budget agent."""
import base64, json, os, re, shutil, subprocess, sys, tempfile
from . import agentkit, config, llm

IMG = {"png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff"}


def pylibs():
    p = os.path.join(config.root(), "runtime", "pylibs-ocr")
    if os.path.isdir(p) and p not in sys.path:
        sys.path.insert(0, p)
    return p


def backend():
    pylibs()
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return "rapidocr"
    except Exception:
        pass
    if shutil.which("tesseract"):
        return "tesseract"
    return "vision"


def ocr_image(cfg, path, be=None):
    be = be or backend()
    if be == "rapidocr":
        from rapidocr_onnxruntime import RapidOCR
        res, _ = RapidOCR()(path)
        lines = sorted(res or [], key=lambda r: (round(r[0][0][1] / 12), r[0][0][0]))
        return "\n".join(r[1] for r in lines), "rapidocr"
    if be == "tesseract":
        p = subprocess.run(["tesseract", path, "stdout"], capture_output=True, text=True, timeout=120)
        return p.stdout.strip(), "tesseract"
    from . import screen
    r = llm.complete(cfg, "vision", [{"role": "system", "content": "Transcribe ALL text in the image exactly, line by line. Output only the text."},
                                     {"role": "user", "content": "Read this.", "images": [screen.data_url(path)]}], max_tokens=1200)
    return r["text"].strip(), "vision model " + str(r.get("model", ""))


def pdf_pages(path, tmp):
    """Text layer first; scanned pages are rendered with pdftoppm or their embedded images are extracted."""
    v = os.path.join(config.HUB_DIR, "vendor")
    if v not in sys.path:
        sys.path.insert(0, v)
    from pypdf import PdfReader
    rd = PdfReader(path)
    text = "\n\n".join((p.extract_text() or "") for p in rd.pages[:50])
    if len(text.strip()) > 40 * min(len(rd.pages), 50):
        return text, []
    if shutil.which("pdftoppm"):
        subprocess.run(["pdftoppm", "-r", "200", "-png", "-l", "20", path, os.path.join(tmp, "p")], check=False, timeout=300)
        return "", sorted(os.path.join(tmp, f) for f in os.listdir(tmp) if f.endswith(".png"))
    imgs = []
    for i, p in enumerate(rd.pages[:20]):
        for j, im in enumerate(p.images):
            fp = os.path.join(tmp, f"p{i:03d}-{j}-{im.name}")
            with open(fp, "wb") as f:
                f.write(im.data)
            imgs.append(fp)
    return "", imgs


def receipt_fields(cfg, text):
    r = llm.complete(cfg, "scan", [{"role": "system", "content": "Extract receipt fields as JSON: {\"merchant\":..., \"date\":\"YYYY-MM-DD\", \"total\": number, \"currency\": \"NGN|USD|...\"}. Only JSON."},
                                   {"role": "user", "content": text[:4000]}], max_tokens=200)
    m = re.search(r"\{.*\}", r["text"], re.S)
    return json.loads(m.group(0)) if m else {}


def run(cfg, task, session, skill=None, req=None):
    req = req or {}
    t = task or ""
    tmp = tempfile.mkdtemp(prefix="aio-ocr-")
    try:
        items = []
        for i, im in enumerate(req.get("images") or []):
            fp = os.path.join(tmp, f"att{i}.png")
            with open(fp, "wb") as f:
                f.write(base64.b64decode(im.split(",", 1)[-1]))
            items.append(fp)
        items += agentkit.find_files(t, IMG | {"pdf"})
        if not items:
            return {"text": "Attach a photo/screenshot or name an image or scanned PDF, e.g. \"scan receipt.jpg\" or \"extract the text from contract-scan.pdf\".",
                    "via": "-", "model": "-"}
        texts, used = [], set()
        for p in items[:10]:
            label = "attached image" if p.startswith(tmp) else os.path.basename(p)
            if p.lower().endswith(".pdf"):
                txt, pages = pdf_pages(p, tmp)
                if txt:
                    texts.append(f"--- {label} (text layer) ---\n{txt}")
                    used.add("pdf text layer")
                for pg in pages:
                    s, b = ocr_image(cfg, pg)
                    texts.append(f"--- {label} {os.path.basename(pg)} ---\n{s}")
                    used.add(b)
            else:
                s, b = ocr_image(cfg, p)
                texts.append(f"--- {label} ---\n{s}")
                used.add(b)
        full = "\n\n".join(texts).strip()
        name = agentkit.save_text("scan", "txt", full)
        out = {"text": (full[:6000] or "(no text found)") + f"\n\nSaved to {name}. OCR: {', '.join(sorted(used))}.", "via": "local",
               "model": ", ".join(sorted(used)), "files_out": [name]}
        if re.search(r"\b(receipt|invoice|bill)\b", t, re.I) and full:
            try:
                f = receipt_fields(cfg, full)
                if f.get("total"):
                    out["receipt"] = f
                    out["text"] += (f"\nReceipt: {f.get('merchant', '?')} · {f.get('date', '?')} · {f.get('currency', '')} {f['total']}. "
                                    f"Say \"spent {f['total']} at {f.get('merchant', 'the shop')}\" to log it in your budget.")
            except Exception:
                pass
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
