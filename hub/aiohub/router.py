"""Pick an engine for a task. Weighted keyword rules first; when the result is ambiguous the brain model is asked to
classify (router.llm = ambiguous), so the brain stays the router while simple cases cost no model call.
Only enabled engines are considered (add-ons are enabled by the installer)."""
import re
from . import ENGINES, config, llm

# (regex, weight)
RULES = {
    "research": [(r"https?://", 1), (r"\b(search|look ?up|google|research|find (out|info|sources)|latest|news|today'?s?|"
                  r"this week|current(ly)?|who (is|was|won)|what happened|sources?|cite|summari[sz]e (this|the) (page|article|link|site|url)|"
                  r"compare (prices|reviews)|reviews? of|release date|weather)\b", 1)],
    "tools": [(r"\b(run|execute)\b.{0,25}\b(script|program|code|file|command|\w+\.py)\b", 4),
              (r"\b(run|execute|shell|terminal|command line|bash|powershell|cmd)\b", 2),
              (r"\b(file|files|folder|directory|dir|path|csv|json|zip)\b", 1),
              (r"\b(write|create|make|save|edit|rename|delete|list|read|open|move|copy)\b.{0,30}\b(file|folder|directory)\b", 2),
              (r"\b(pip|npm|install|uninstall|download)\b", 1)],
    "reasoning": [(r"\b(prove|proof|solve|equation|calculate|compute|math|logic|puzzle|riddle|step[- ]by[- ]step|reason (it )?out|"
                   r"think (hard|carefully|deeply)|probability|derive|how many|which is (bigger|larger|better)|pros and cons|trade-?offs?|"
                   r"strategy)\b", 1), (r"\d+\s*[\+\-\*/\^x×÷]\s*\d+", 1)],
    "coding": [(r"```", 2), (r"\b(code|coding|function|class|method|bug|debug(ging)?|traceback|stack ?trace|exception|compile[dr]?|syntax|"
                r"refactor|regex|unit tests?|api endpoint|sql query|algorithm|snippet|script|program)\b", 2),
               (r"\b(python|javascript|typescript|java|c\+\+|c#|rust|golang|php|ruby|kotlin|swift|bash script|html|css|react|node\.?js|flutter|dart)\b", 2),
               (r"\b(fix|write|implement|review|optimi[sz]e|convert|port)\b.{0,40}\b(code|function|script|program|class|query|bug)\b", 2),
               (r"\b(TypeError|ValueError|NameError|SyntaxError|NullPointer|segfault|undefined is not|cannot read propert)", 3)],
    "documents": [(r"\b(my|the|this|that|uploaded|attached)\s+(pdf|docx?|document|documents|files?|notes|report|contract|paper|manuscript|handbook|cv|resume)\b", 3),
                  (r"\b(according to|in|from) (the|my) (pdf|document|file|report|contract|notes|paper)\b", 3),
                  (r"\b(chat with|ask) (my )?(documents|files|pdfs?)\b", 3), (r"\b(which|what) page\b", 2),
                  (r"\b\w+\.(pdf|docx)\b", 3), (r"\b\w+\.(md|txt)\b.{0,40}\b(say|says|mention|about|summar\w+|explain)\b", 3)],
    "vision": [(r"\b(this|the|my|attached|uploaded)\s+(image|picture|photo|screenshot|screen ?shot|diagram|chart|meme|receipt)\b", 3),
               (r"\b(what'?s|what is) (in|on) (this|the) (image|picture|photo|screenshot)\b", 3),
               (r"\b(describe|read|ocr|caption|identify objects)\b.{0,30}\b(image|picture|photo|screenshot)\b", 3)],
    "voice": [(r"\b(read (this|that|it) (out )?(aloud|loud)|say (this|that) aloud|speak (this|that|the following|these words)|text[- ]to[- ]speech|tts|transcribe|"
               r"speech[- ]to[- ]text|stt|voice message|audio file)\b", 3)],
    "image": [(r"\b(draw|paint|generate|create|make|render|design|illustrate)\b.{0,25}\b(image|picture|photo|illustration|artwork|painting|logo|wallpaper|poster|portrait|sketch)\b", 4),
              (r"\b(image of|picture of|photo of|drawing of|painting of)\b", 2), (r"\b(stable diffusion|text[- ]to[- ]image)\b", 4)],
    "video": [(r"\b(make|create|generate|render|produce|shoot|film|turn|animate)\b.{0,40}\b(video|clip|film|movie|short film|animation|drama)\b", 5),
              (r"\b(drama video|text[- ]to[- ]video|video (of|from) (this|my|the) (script|scene|story))\b", 6),
              (r"\b(shot list|movie mode|short film|real movie)\b", 6),
              (r"\b(scene|script|story)\b.{0,40}\b(into|to|as) (a )?(video|clip|film|movie)\b", 6)],
    "editor": [(r"\b(trim|cut|crop|rotate|resize|merge|join|split|compress|watermark|retouch|touch[- ]?up|collage|speed up|slow (it )?down|fade (in|out)|mute)\b.{0,50}\b(video|clip|movie|film|footage|photo|picture|image|pic|selfie|audio|song|recording|pdf|pdfs|document|docx|it|them|these)\b", 6),
               (r"\b(edit|editor)\b.{0,30}\b(video|clip|movie|photo|picture|image|pdf|document|docx|spreadsheet|file)\b|\b(video|photo|image|pdf) editor\b", 6),
               (r"\b(remove|replace|change)\b.{0,15}\b(background|bg)\b|\b(add|put)\b.{0,25}\b(music|soundtrack|subtitles|captions|title|watermark)\b.{0,30}\b(video|clip|it|photo|picture)\b", 6),
               (r"\b(convert|export|save|turn)\b.{0,40}\b(to|as|into) (a |an )?(pdf|docx|word document|odt|markdown|html|xlsx|csv|pptx|mp4|mp3|gif|webm|png|jpg|jpeg|webp)\b", 5),
               (r"\b(compress|shrink)\b.{0,30}\b(for )?(whatsapp|phone)\b|\b(auto[- ]?subtitles?|extract (the )?audio|extract pages?|merge (the |these |my )?pdfs?|split (the |this )?pdf|fill (in )?(the |this )?(pdf |form))\b", 6),
               (r"\b(trim|cut|chop)\b.{0,12}\b(first|last)\s+\d+|\badd (a |an )?(title|caption|watermark|music|soundtrack|subtitles|captions|fade)\b|\b(fade (it )?(in|out)|speed (it )?up|slow[- ]motion|black and white|black & white|grayscale|sepia|watermark|collage|retouch|remove the (background|bg)|crop (it )?to|resize (it )?to)\b", 4),
               (r"\b(set cell|set [A-Z]{1,2}\d+ to|add a row|sort (the )?(sheet|spreadsheet|csv))\b|\breplace [\"'].{1,60}[\"'] with\b", 5),
               (r"\b[\w-]+\.(mp4|mov|mkv|webm|mp3|wav|m4a|png|jpe?g|webp|docx|odt|xlsx|csv|pptx|pdf)\b.{0,60}\b(trim|cut|crop|rotate|resize|convert|compress|merge|split|replace|brighter|darker|watermark|remove)\b", 4)],
    "browser": [(r"\b(browse|browser|navigate to|surf)\b", 4),
                (r"\b(go to|open|visit|head to|pull up|load)\b.{0,30}\b(site|website|web ?site|web ?page|homepage|[\w-]+\.(com|org|net|io|ng|co|gov|edu|dev|ai|app|info)(/\S*)?)\b", 4),
                (r"\b(log ?in to|sign ?in to|fill (in|out) (the|this) form|click (on )?(the|a) (button|link)|scroll (down|up) (the|this) page)\b", 3),
                (r"\bon (the|this) (site|website|web ?page)\b", 2), (r"\bsearch (on|in|at) [\w.-]+\.(com|org|net|io)\b", 4)],
    "forex": [(r"\b(forex|fx|currency pair|pips?|lot size|spread|stop[- ]?loss|take[- ]?profit|trade idea|trade setup|paper trad\w*|backtest\w*|"
               r"candlestick|support and resistance|bollinger|macd|rsi|atr|ema|sma|leverage|position siz\w+|risk:?reward|walk[- ]forward)\b", 2),
              (r"\b(eur|gbp|usd|jpy|chf|aud|nzd|cad|ngn|zar)\s*[/\-_ ]?\s*(eur|gbp|usd|jpy|chf|aud|nzd|cad|ngn|zar)\b", 4),
              (r"\b(buy|sell|long|short)\b.{0,20}\b(eur|gbp|usd|jpy|chf|aud|nzd|cad)", 3),
              (r"\b(oanda|metatrader|mt5|mt4|trading bot|auto[- ]?trad\w*)\b", 3),
              (r"\b(analy[sz]e|analysis|read|check|look at)\b.{0,18}\b(the )?(chart|candles?|pair|technicals?|price action)\b", 3), (r"\b(technical analysis|technicals)\b", 2)],
    "scheduler": [(r"\bremind me\b", 5), (r"\b(set|create|add|make|schedule)\b.{0,12}\b(a |an |me a )?(reminder|alarm|schedule|automation|scheduled (task|job))\b", 5),
                  (r"\b(every|each)\s+(day|morning|afternoon|evening|night|weekday|weekdays|weekend|hour|\d+\s*(minutes?|mins?|hours?)|(mon|tues?|wednes|thurs?|fri|satur|sun)day)\b", 4),
                  (r"\bin\s+\d+\s*(minutes?|mins?|hours?|days?)\b.{0,40}\b(tell|remind|notify|ping|alert|check|send|read)\b", 4),
                  (r"\b(tell|ping|notify|alert) me (at|in \d|every|tomorrow)\b", 3),
                  (r"\b(alert|notify|tell|warn|ping|let|inform) me( know)?,? (when|if|once|as soon as|the moment)\b.{0,80}\b(above|below|over|under|reach(es)?|hits?|crosses?|rsi|drops?|falls?|rises?|moves?|says?|changes?)\b", 9),
                  (r"\bwatch\b.{0,120}\b(and|then) (alert|notify|tell|ping|let) me\b", 9), (r"\b(price|rsi) alert\b", 9),
                  (r"\b(list|show|cancel|delete|pause|resume|clear)\b.{0,25}\b(my )?(reminders?|schedules?|scheduled|automations?)\b", 5),
                  (r"\b(daily|hourly|weekly|monthly)\b.{0,30}\b(digest|summary|report|reminder|check|briefing|news|alert)\b", 3), (r"\bautomate\b", 2)],
    "translator": [(r"\btranslate\b", 4), (r"\btranslat(ion|ing|or)s?\b", 2),
                   (r"\bhow (do|would|can|should) (you|i|we) say\b.{0,80}\b(in|into) (the )?(nigerian )?(hausa|yoruba|yorùbá|igbo|pidgin|naija|french|arabic|spanish|portuguese|german|swahili)\b", 6),
                   (r"\b(say|write|put|word|phrase|type|tell (him|her|them))\b.{0,60}\b(in|into) (the )?(nigerian )?(hausa|yoruba|yorùbá|igbo|pidgin|naija|french|arabic|spanish|portuguese|german|swahili)\b", 4),
                   (r"\b(what is|what'?s|what does)\b.{0,50}\b(in|into) (the )?(nigerian )?(hausa|yoruba|yorùbá|igbo|pidgin|naija|french|arabic|spanish|portuguese|german|swahili)\b", 4),
                   (r"\b(hausa|yoruba|yorùbá|igbo|pidgin|naija|french|arabic|spanish|portuguese|german|swahili) (translation|version)\b", 4), (r"\b(in|into) (the )?(nigerian )?(pidgin|hausa|yoruba|igbo)\b", 3)],
    "data": [(r"\b(analy[sz]e|analysis|chart|plot|graph|visuali[sz]e|statistics|stats|summari[sz]e|insights?|pivot|group(ed)? by|trend|average|total)\b.{0,80}\.(csv|xlsx|tsv)\b", 7),
             (r"\b\w+\.(csv|xlsx|tsv)\b", 3), (r"\b(data analy\w+|spreadsheet|excel (file|sheet)|dataset)\b", 3)],
    "crypto": [(r"\b(bitcoin|btc|ethereum|eth|solana|sol|usdt|usdc|bnb|xrp|dogecoin|doge|cardano|tron|trx|shiba|pepe|litecoin|ltc|crypto(currenc(y|ies))?|altcoins?|memecoins?|coingecko)\b", 4),
               (r"\b(crypto portfolio|my (crypto )?holdings|seed phrase|private key)\b", 6)],
    "budget": [(r"\b(budget|expenses?|expense tracker|spending|ledger|how much (did )?i spen[dt]|money i spent)\b", 5),
               (r"\b(spent|paid)\s+(\u20a6|n|ngn|\$)?\s*\d", 6), (r"\b(received|got paid)\s+(\u20a6|ngn|\$)?\s*\d[\d,.]*\s*(k|m)?\b", 5), (r"\bundo last entry\b", 8)],
    "social": [(r"\b(tweets?|captions?|hashtags?|instagram|tiktok|facebook post|linkedin post|whatsapp status|content (calendar|plan|ideas)|social media|"
                r"posts? for (my )?(x|twitter|instagram|page|brand|business))\b", 6)],
    "email": [(r"\b(e-?mails?|inbox|gmail|outlook mail|yahoo mail)\b", 5), (r"\bsend draft\s*#?\d", 9), (r"\b(list|show) (my )?drafts\b", 7)],
    "meeting": [(r"\b(meeting|minutes|call recording|voice note|lecture|podcast|interview|recording)\b.{0,50}\b(notes?|summar\w+|transcri\w+|action items|minutes)\b", 6),
                (r"\b(summari[sz]e|transcribe|notes from|minutes (of|from))\b.{0,60}\.(mp3|m4a|wav|ogg|webm|mp4|vtt|srt)\b", 7), (r"\baction items\b", 4)],
    "scan": [(r"\b(ocr|scan(ned)?( doc\w*| pdf| page| receipt| this| the| my)?|extract (the |all )?text|copy (the )?text (from|out of)|text (from|in) (this|the|my) (image|photo|picture|pdf|receipt|scan|screenshot))\b", 5),
             (r"\b(receipt|invoice)\b", 2)],
    "music": [(r"\b(make|create|generate|compose|produce|give me)\b.{0,50}\b(music|song|beat|soundtrack|instrumental|background score|jingle|melody|sound ?track)\b", 8),
              (r"\b(musicgen|background music|soundtrack)\b", 3)],
    "screen": [(r"\b(look at|see|read|check|describe|explain|what'?s on|what is on|help me with|what am i looking at|summari[sz]e)\b.{0,30}\b(my |the |this |current )?(screen|desktop|display)\b", 5),
               (r"\bwhat(?:'?s| is) (?:on|in) my (?:screen|display|desktop)\b", 6), (r"\bwhat am i (looking|staring) at\b", 5),
               (r"\b(take|grab|capture) a screenshot\b", 4), (r"\bmy screen\b", 3), (r"\b(error|dialog|popup|message|window) (on|in) my screen\b", 5)],
}
_C = {e: [(re.compile(r, re.I), w) for r, w in rs] for e, rs in RULES.items()}
ENGINE_HELP = {
    "brain": "general chat, writing, planning, memory, anything conversational",
    "research": "needs fresh facts from the web: search, read pages, news, citations",
    "tools": "needs to touch files, run shell commands or programs on this computer",
    "reasoning": "hard maths, logic, proofs, multi-step analysis, careful decisions",
    "coding": "write, explain, review, debug or fix code (can run it through the tools engine)",
    "documents": "answer from the user's own PDF/DOCX/TXT/MD files, citing file and page",
    "vision": "look at images and screenshots: describe, read text, answer questions",
    "voice": "speech: transcribe audio, read text aloud",
    "image": "generate a picture from a text description",
    "video": "turn a drama script or scene idea into short video clips stitched into one video (voiceover, subtitles)",
    "editor": "edit files: videos (trim, cut, merge, music, titles, subtitles, compress), photos (crop, filters, background removal, watermark, collage) and documents (find/replace, convert DOCX/PDF/XLSX, merge/split PDFs, make a DOCX/PDF from text); always writes a new file",
    "browser": "drive a real web browser: open sites, search, click, type, scroll, read pages, take screenshots, download files",
    "team": "a big multi-part job: a planner splits it into steps, runs several agents in order and a reviewer checks the result",
    "translator": "translate text between English, French, Arabic, Nigerian Pidgin, Hausa, Yoruba and Igbo (small-language quality is limited and flagged)",
    "scheduler": "set reminders and automations in plain English (\"every morning at 7 ...\", \"in 20 minutes remind me ...\"), list or cancel them",
    "screen": "look at the user's screen right now (screenshot + vision) and help with what is on it",
    "data": "analyse a CSV / Excel / JSON file: statistics, totals by group, charts and insights (numbers computed in code)",
    "crypto": "read-only crypto prices, 24h change, technicals and a holdings tracker (never trades)",
    "budget": "log spending and income in plain English (naira by default), monthly budgets, reports and CSV export",
    "social": "draft social media posts, captions, hashtags and weekly content calendars (drafts only, never posts)",
    "email": "summarise and search the user's inbox (read-only), flag scams, draft replies; sending needs the user's approval",
    "meeting": "turn a meeting recording or transcript into notes: summary, decisions, action items",
    "scan": "OCR: read the text in photos, screenshots, scanned PDFs and receipts",
    "music": "generate original instrumental music / soundtracks (MusicGen or a built-in synth)",
    "forex": "currency prices, technical analysis, trade ideas, backtests, paper trading",
}
TIE_ORDER = ("scheduler", "screen", "email", "budget", "music", "meeting", "scan", "social", "crypto", "data", "translator", "forex", "browser", "editor", "video", "image", "vision", "documents", "tools", "coding", "research", "reasoning")


def score(text):
    return {e: sum(w for rx, w in rxs if rx.search(text or "")) for e, rxs in _C.items()}


def enabled_engines(cfg):
    from . import selfext
    out = [e for e in ENGINES if config.addon_enabled(cfg, e)]
    for e in selfext.list_enabled():
        if e["name"] not in out:
            out.append(e["name"])
            ENGINE_HELP.setdefault(e["name"], e.get("description") or e["name"])
    return out


def classify_llm(cfg, text, allowed):
    prompt = ("You are a router. Pick ONE engine for the user's task and answer with just its name.\n" +
              "\n".join(f"- {e}: {ENGINE_HELP[e]}" for e in allowed) + f"\n\nTask: {text[:1500]}\nEngine:")
    r = llm.complete(cfg, "brain", [{"role": "user", "content": prompt}], max_tokens=8, mode="light")
    m = re.search(r"\b(" + "|".join(allowed) + r")\b", r["text"].lower())
    return m.group(1) if m else "brain"


def route(cfg, text, use_llm=None, has_image=False, has_audio=False):
    """Return (engine, reason)."""
    allowed = enabled_engines(cfg)
    if "screen" not in allowed:
        allowed = allowed + ["screen"]          # routable even when OFF so the user gets the "turn it on in Settings" answer, not a guess from the brain
    if has_image and "scan" in allowed and score(text).get("scan", 0) > 0:
        return "scan", "image attached + text extraction"
    if has_image and "vision" in allowed:
        return "vision", "image attached"
    if has_audio and "voice" in allowed:
        return "voice", "audio attached"
    s = {e: v for e, v in score(text).items() if e in allowed}
    # self-built extensions: score by overlap of their trigger words with the request
    try:
        from . import selfext
        tw = set(re.findall(r"[a-z0-9]{3,}", (text or "").lower()))
        for e in selfext.list_enabled():
            if e["name"] not in allowed:
                continue
            trig = set((e.get("use_when") or e.get("description") or e["name"]).lower().split())
            trig |= set(e["name"].replace("-", " ").split())
            shared = len(tw & {x for x in trig if len(x) >= 3})
            if shared:
                s[e["name"]] = s.get(e["name"], 0) + shared * 2
    except Exception:
        pass
    mode = use_llm if use_llm is not None else cfg.get("router", {}).get("llm", "ambiguous")
    top = max(s.values()) if s else 0
    if top == 0:
        if mode == "always":
            try:
                return classify_llm(cfg, text, allowed), "brain-router (model)"
            except llm.LLMError:
                pass
        return "brain", "default"
    tied = [e for e, v in s.items() if v == top]
    if mode == "always" or (mode == "ambiguous" and len(tied) > 1):
        try:
            return classify_llm(cfg, text, allowed), "brain-router (model)"
        except llm.LLMError:
            pass
    if len(tied) > 1:
        for e in TIE_ORDER:
            if e in tied:
                return e, f"rules tie {tied}"
    return tied[0], "rules " + str({e: v for e, v in s.items() if v})
