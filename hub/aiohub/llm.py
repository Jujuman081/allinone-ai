"""Model access: local (Ollama native API, or any OpenAI-compatible local server such as llama.cpp's llama-server)
and hosted OpenAI-compatible APIs, with streaming, vision input, embeddings and the light/deep thinking modes.
`complete()` applies the per-engine profile (local | api | hybrid) and the thinking mode (light | deep)."""
import json, re, threading, time, urllib.request, urllib.error
from . import activity, config

THINK_RE = re.compile(r"<think>(.*?)</think>", re.S)
NEED_DEEP = "NEED_DEEP"
HEDGE_RE = re.compile(r"^\W*(i'?m not (sure|certain)|i (do not|don'?t) (know|have enough)|i (cannot|can'?t) (determine|tell|be sure)|"
                      r"it'?s (unclear|hard to say)|not enough information)", re.I)

RUN = threading.local()   # per-request context: mode, on_token, on_notice, source (set by engines.ask)


class LLMError(Exception):
    pass


def _ctx(name, default=None):
    return getattr(RUN, name, default)


def _post(url, payload, headers=None, timeout=600):
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:300]
        raise LLMError(f"HTTP {e.code}: {config.redact(body)}") from None
    except Exception as e:  # connection refused, timeout, bad JSON
        raise LLMError(f"{type(e).__name__}: {config.redact(str(e))[:200]}") from None


def _post_stream(url, payload, headers=None, timeout=600):
    """Yield decoded lines of a streaming response (NDJSON or SSE)."""
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    yield line
    except urllib.error.HTTPError as e:
        raise LLMError(f"HTTP {e.code}: {config.redact(e.read().decode('utf-8', 'replace')[:300])}") from None
    except LLMError:
        raise
    except Exception as e:
        raise LLMError(f"{type(e).__name__}: {config.redact(str(e))[:200]}") from None


def _get(url, timeout=3):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode())


def split_thinking(text):
    """Separate <think>...</think> blocks (DeepSeek-R1 / Qwen3 style) from the answer."""
    thoughts = "\n".join(t.strip() for t in THINK_RE.findall(text or ""))
    answer = THINK_RE.sub("", text or "")
    if "<think>" in answer:          # unterminated block (ran out of tokens)
        thoughts += answer.split("<think>", 1)[1]
        answer = answer.split("<think>", 1)[0]
    return answer.strip(), thoughts.strip()


class _Sink:
    """Collects streamed answer text, hides inline <think> blocks, and (light mode) holds back the first few
    characters so a NEED_DEEP marker never reaches the user/speaker."""

    def __init__(self, cb, guard_marker):
        self.cb, self.guard, self.buf, self.out, self.think = cb, guard_marker, "", "", ""
        self.in_think, self.released, self.marker = False, not guard_marker, False

    def feed(self, piece):
        self.buf += piece
        while True:
            if self.in_think:
                i = self.buf.find("</think>")
                if i < 0:
                    self.think += self.buf
                    self.buf = ""
                    return
                self.think += self.buf[:i]
                self.buf = self.buf[i + 8:]
                self.in_think = False
                continue
            i = self.buf.find("<think>")
            if i >= 0:
                self._emit(self.buf[:i])
                self.buf = self.buf[i + 7:]
                self.in_think = True
                continue
            keep = 0                                   # don't emit a partial "<think>" tag
            for n in range(min(6, len(self.buf)), 0, -1):
                if "<think>".startswith(self.buf[-n:]):
                    keep = n
                    break
            self._emit(self.buf[:len(self.buf) - keep])
            self.buf = self.buf[len(self.buf) - keep:]
            return

    def _emit(self, t):
        if not t:
            return
        if not self.released:
            self.held = getattr(self, "held", "") + t
            if len(self.held) < len(NEED_DEEP) and NEED_DEEP.startswith(self.held.strip().upper()[:len(NEED_DEEP)]):
                return
            if self.held.strip().upper().startswith(NEED_DEEP):
                self.marker = True
                self.released = True
                self.held = ""
                self.cb = None
                return
            self.released, t, self.held = True, self.held, ""
        self.out += t
        if self.cb:
            self.cb(t)

    def finish(self):
        if self.buf and not self.in_think:
            self._emit(self.buf)
        if not self.released and getattr(self, "held", ""):
            if self.held.strip().upper().startswith(NEED_DEEP):
                self.marker = True
            else:
                self.out += self.held
                if self.cb:
                    self.cb(self.held)
            self.held = ""
        return self.out.strip(), self.think.strip()


def _b64(data_url):
    return data_url.split(",", 1)[1] if data_url.startswith("data:") and "," in data_url else data_url


def _openai_messages(messages):
    """Internal messages may carry "images": [data URLs]; convert to OpenAI-style content parts."""
    out = []
    for m in messages:
        if m.get("images"):
            parts = [{"type": "text", "text": m.get("content", "")}] + [
                {"type": "image_url", "image_url": {"url": u if u.startswith("data:") else "data:image/png;base64," + u}}
                for u in m["images"]]
            out.append({"role": m["role"], "content": parts})
        else:
            out.append({"role": m["role"], "content": m.get("content", "")})
    return out


def local_models(cfg):
    loc = cfg["local"]
    try:
        if loc.get("kind", "ollama") == "ollama":
            return [m["name"] for m in _get(loc["base_url"].rstrip("/") + "/api/tags").get("models", [])]
        return [m["id"] for m in _get(loc["base_url"].rstrip("/") + "/models").get("data", [])]
    except Exception:
        return None   # server not reachable


def has_model(models, want):
    return bool(models) and any(m == want or m == want + ":latest" or m.split(":")[0] == want for m in models)


def call_local(cfg, model, messages, think=False, max_tokens=None, timeout=600, stream_cb=None, guard_marker=False):
    loc = cfg["local"]
    base = loc["base_url"].rstrip("/")
    if loc.get("kind", "ollama") == "ollama":
        opts = {"num_ctx": int(loc.get("num_ctx", 8192))}
        if max_tokens:
            opts["num_predict"] = int(max_tokens)
        msgs = [dict(m, images=[_b64(u) for u in m["images"]]) if m.get("images") else m for m in messages]
        payload = {"model": model, "messages": msgs, "stream": bool(stream_cb or guard_marker), "options": opts,
                   "keep_alive": loc.get("keep_alive", "20m"), "think": bool(think)}

        def go():
            if not payload["stream"]:
                r = _post(base + "/api/chat", payload, timeout=timeout)
                msg = r.get("message", {})
                answer, inline = split_thinking(msg.get("content", ""))
                return {"text": answer, "thinking": (msg.get("thinking") or inline or "").strip(),
                        "truncated": r.get("done_reason") == "length"}
            sink, thinking, truncated, t_first = _Sink(stream_cb, guard_marker), "", False, None
            think_buf = ["", time.time()]
            for line in _post_stream(base + "/api/chat", payload, timeout=timeout):
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                m = d.get("message", {})
                activity.checkpoint()
                if m.get("thinking"):
                    thinking += m["thinking"]
                    think_buf[0] += m["thinking"]
                    if len(think_buf[0]) > 60 or time.time() - think_buf[1] > 0.4:
                        activity.emit("thinking", text=activity.trim(think_buf[0], 400)); think_buf[0], think_buf[1] = "", time.time()
                if m.get("content"):
                    if t_first is None:
                        t_first = time.time()
                    sink.feed(m["content"])
                if d.get("done"):
                    truncated = d.get("done_reason") == "length"
            if think_buf[0]:
                activity.emit("thinking", text=activity.trim(think_buf[0], 400))
            text, inline = sink.finish()
            return {"text": text, "thinking": (thinking or inline).strip(), "truncated": truncated, "marker": sink.marker}
        try:
            r = go()
        except LLMError as e:
            if "think" in str(e).lower():          # model without thinking support
                payload.pop("think")
                r = go()
            else:
                raise
        r.update(model=model, via="local")
        return r
    payload = {"model": model, "messages": _openai_messages(messages)}
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)
    r = _post(base + "/chat/completions", payload, timeout=timeout)
    answer, thoughts = split_thinking(r["choices"][0]["message"].get("content") or "")
    if stream_cb and answer:
        stream_cb(answer)
    return {"text": answer, "thinking": thoughts, "model": model, "via": "local", "truncated": False}


def call_api(api, model, messages, max_tokens=None, timeout=180, stream_cb=None, guard_marker=False):
    if not api["key"]:
        raise LLMError("no API key configured (data/config/api.env)")
    payload = {"model": model, "messages": _openai_messages(messages)}
    if max_tokens:
        payload["max_tokens"] = int(max_tokens)
    hdr = {"Authorization": "Bearer " + api["key"]}
    if stream_cb or guard_marker:
        payload["stream"] = True
        sink, reasoning, truncated = _Sink(stream_cb, guard_marker), "", False
        for line in _post_stream(api["base_url"] + "/chat/completions", payload, headers=hdr, timeout=timeout):
            if not line.startswith("data:") or line.endswith("[DONE]"):
                continue
            try:
                ch = json.loads(line[5:].strip())["choices"][0]
            except (ValueError, KeyError, IndexError):
                continue
            dl = ch.get("delta") or {}
            reasoning += dl.get("reasoning_content") or dl.get("reasoning") or ""
            if dl.get("content"):
                sink.feed(dl["content"])
            if ch.get("finish_reason") == "length":
                truncated = True
        text, inline = sink.finish()
        return {"text": text, "thinking": (reasoning or inline).strip(), "model": model, "via": "api",
                "truncated": truncated, "marker": sink.marker}
    r = _post(api["base_url"] + "/chat/completions", payload, headers=hdr, timeout=timeout)
    try:
        m = r["choices"][0]["message"]
    except (KeyError, IndexError):
        raise LLMError("unexpected API response") from None
    answer, thoughts = split_thinking(m.get("content") or "")
    thoughts = (m.get("reasoning_content") or m.get("reasoning") or thoughts or "").strip()
    return {"text": answer, "thinking": thoughts, "model": model, "via": "api",
            "truncated": r["choices"][0].get("finish_reason") == "length"}


def engine_mode(cfg, engine):
    return cfg["engines"].get(engine, {}).get("mode") or cfg.get("profile", "hybrid")


def _api_model(api, ecfg, engine):
    return ecfg.get("api_model") or api.get({"reasoning": "reasoning_model", "coding": "coding_model",
                                             "vision": "vision_model"}.get(engine, "model"), api["model"])


def light_model(cfg, engine, models=None):
    """The small fast model used in light mode for conversational engines (falls back to the engine's own model
    with thinking off when the small model isn't downloaded)."""
    th = cfg.get("thinking", {})
    lm = th.get("light_model", "")
    if lm and engine in th.get("light_engines", []):
        if models is None:
            models = local_models(cfg)
        if models is None or has_model(models, lm):
            return lm
    return cfg["engines"][engine]["local_model"]


def complete(cfg, engine, messages, max_tokens=None, escalate=False, mode=None, stream=False):
    """Run one chat completion for `engine`, honouring local/api/hybrid and the light/deep thinking mode.
    mode=None uses the request context (engines.ask sets it); with no context it behaves as the classic v2.0 call.
    Returns dict: text, thinking, model, via (local|api), notes, seconds, low_confidence, truncated."""
    ecfg = cfg["engines"][engine]
    api = config.api_settings()
    prof = engine_mode(cfg, engine)
    th = cfg.get("thinking", {})
    mode = mode or _ctx("mode")
    cb = _ctx("on_token") if stream else None
    api_model = _api_model(api, ecfg, engine)
    hyb = cfg.get("hybrid", {})
    size = sum(len(m.get("content", "")) for m in messages)
    notes, think, model, max_t = [], bool(ecfg.get("think", False)), ecfg["local_model"], max_tokens
    guard_marker = False
    if mode == "light":
        model = light_model(cfg, engine)
        think = False
        cap = int((th.get("light_max_tokens") or {}).get(engine, th.get("light_max_tokens_default", 300))) \
            if isinstance(th.get("light_max_tokens"), dict) else int(th.get("light_max_tokens", 300))
        max_t = min(max_tokens, cap) if max_tokens else cap
        guard_marker = bool(th.get("escalate", True)) and _ctx("allow_escalate", False) and engine in th.get("light_engines", [])
        if guard_marker:
            messages = [dict(m) for m in messages]
            messages[0] = dict(messages[0], content=messages[0]["content"] + (
                "\nQuick-answer mode: reply briefly (1-3 sentences). If the question needs careful multi-step thinking, or "
                f"you are unsure, reply with exactly {NEED_DEEP} and nothing else."))
    elif mode == "deep":
        think = bool(ecfg.get("think", False)) or engine in th.get("deep_think_engines", [])
        max_t = max_tokens
        dm = th.get("deep_model", "")
        if dm and engine in th.get("deep_model_engines", ["brain", "research", "documents", "forex", "browser", "team", "tools", "translator"]):
            lm = local_models(cfg)
            if lm is None or has_model(lm, dm):
                model = dm                                   # e.g. a 32B deep model next to an 8B/4B light model
    deep_api = mode == "deep" and prof == "hybrid" and api["key"] and th.get("deep_prefers_api", True)
    want_api_first = prof == "api" or (prof == "hybrid" and api["key"] and (deep_api or escalate or (
        mode != "light" and engine in hyb.get("escalate_engines", []) and size > int(hyb.get("escalate_chars", 6000)))))
    t0 = time.time()
    first = {"t": None}
    if cb:
        _cb = cb

        def cb(t, _cb=_cb):
            if first["t"] is None:
                first["t"] = time.time() - t0
            _cb(t)

    def finish(r):
        r.update(notes=notes, seconds=round(time.time() - t0, 2), mode=mode or "legacy",
                 first_token=round(first["t"], 2) if first["t"] is not None else None)
        txt = r.get("text", "")
        if mode == "light":
            if r.pop("marker", False) or txt.strip().upper().startswith(NEED_DEEP):
                r["text"], r["low_confidence"] = "", "model asked for deep thinking"
            elif not txt.strip():
                r["low_confidence"] = "empty answer"
            elif HEDGE_RE.match(txt):
                r["low_confidence"] = "hedged answer"
            elif r.get("truncated"):                       # cut at the token cap: trim to the last full sentence
                cut = max(txt.rfind(". "), txt.rfind("! "), txt.rfind("? "), txt.rfind(".\n"))
                if cut > len(txt) // 2:
                    r["text"] = txt[:cut + 1]
        return r

    if want_api_first:
        try:
            r = call_api(api, api_model, messages, max_t, stream_cb=cb)
            if prof == "hybrid":
                notes.append("deep: used API model" if deep_api else "escalated to API")
            return finish(r)
        except LLMError as e:
            if prof == "api":
                raise
            notes.append(f"API failed ({e}); used local")
    try:
        r = call_local(cfg, model, messages, think=think, max_tokens=max_t, timeout=int(hyb.get("local_timeout", 600)),
                       stream_cb=cb, guard_marker=guard_marker)
        if mode == "light" and not r["text"].strip() and not r.get("marker") and (r.get("truncated") or r.get("thinking")):
            # a reasoning model (e.g. deepseek-r1) spent the whole light-mode cap on hidden thinking: give it room instead of
            # returning nothing (the engine's own thinking setting and no cap, bounded by the normal timeout)
            notes.append("light cap used up by thinking; retried without the cap")
            r = call_local(cfg, model, messages, think=bool(ecfg.get("think", False)), max_tokens=max_tokens,
                           timeout=int(hyb.get("local_timeout", 600)), stream_cb=cb, guard_marker=False)
        if prof == "hybrid" and api["key"] and not r["text"].strip() and mode != "light" and not r.get("marker"):
            raise LLMError("empty local answer")
    except LLMError as e:
        if prof == "hybrid" and api["key"] and not want_api_first:
            notes.append(f"local failed ({e}); fell back to API")
            try:
                r = call_api(api, api_model, messages, max_t, stream_cb=cb)
            except LLMError as e2:
                raise LLMError(f"local model: {e}; API: {e2}") from None
        else:
            raise
    return finish(r)


# ---------------------------------------------------------------- embeddings (documents agent)
def embed(cfg, texts, model=None):
    """Embed a list of strings. Local Ollama first (nomic-embed-text), hosted /embeddings when AIO_API_EMBED_MODEL is
    set and the local model is unavailable. Returns (vectors, tag) where tag identifies model+route."""
    ecfg = cfg["engines"]["documents"]
    model = model or ecfg.get("embed_model", "nomic-embed-text")
    loc, base = cfg["local"], cfg["local"]["base_url"].rstrip("/")
    api = config.api_settings()
    mode = engine_mode(cfg, "documents")
    err = None
    if mode != "api":
        try:
            if loc.get("kind", "ollama") == "ollama":
                r = _post(base + "/api/embed", {"model": model, "input": texts, "keep_alive": loc.get("keep_alive", "20m")}, timeout=300)
                return r["embeddings"], "local:" + model
            r = _post(base + "/embeddings", {"model": model, "input": texts}, timeout=300)
            return [d["embedding"] for d in r["data"]], "local:" + model
        except (LLMError, KeyError) as e:
            err = e
    if api["key"] and api["embed_model"] and mode != "local":
        r = _post(api["base_url"] + "/embeddings", {"model": api["embed_model"], "input": texts},
                  headers={"Authorization": "Bearer " + api["key"]}, timeout=120)
        return [d["embedding"] for d in r["data"]], "api:" + api["embed_model"]
    raise LLMError(f"no embedding model available ({err})")
