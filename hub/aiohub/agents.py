"""v2.9 agent directory: what each new agent does, an example request, whether it is ready, and how it hands work on."""
from . import config, router

AGENTS = {
    "data":    {"title": "Data Analyst", "icon": "\U0001F4CA", "example": "analyse sales.csv: total amount by region", "handoff": "budget export -> data chart; data -> social post about the numbers"},
    "crypto":  {"title": "Crypto Watcher", "icon": "\U0001FA99", "example": "BTC and ETH price with technical analysis", "handoff": "crypto -> social (market update drafts); scheduler: daily crypto briefing"},
    "budget":  {"title": "Budget & Expenses", "icon": "\U0001F4B0", "example": "spent 5k on fuel yesterday", "handoff": "scan receipt -> budget; budget export -> data"},
    "social":  {"title": "Content Planner", "icon": "\U0001F4E3", "example": "plan a week of X and Instagram posts for my crypto exchange", "handoff": "social -> image (visuals) -> voice"},
    "email":   {"title": "Email Assistant", "icon": "\u2709\uFE0F", "example": "summarise my unread emails", "handoff": "email -> scheduler (every morning) ; meeting notes -> email draft"},
    "meeting": {"title": "Meeting Notes", "icon": "\U0001F399\uFE0F", "example": "summarise meeting.m4a into notes and action items", "handoff": "meeting -> email draft / scheduler reminders"},
    "scan":    {"title": "Scan & OCR", "icon": "\U0001F9FE", "example": "scan receipt.jpg and log it in my budget", "handoff": "scan -> budget; scan -> translator; scan -> documents"},
    "music":   {"title": "Music & Sound", "icon": "\U0001F3B5", "example": "make a 20 second sad war soundtrack", "handoff": "music -> Content Planner; then ask the Editor to put the track under your video"},
}


def overview(cfg=None):
    cfg = cfg or config.load_config()
    out = []
    for name, a in AGENTS.items():
        ec = cfg["engines"].get(name, {})
        ready = config.addon_enabled(cfg, name)
        extra = {}
        if name == "email":
            extra = {"address": ec.get("address", ""), "imap_host": ec.get("imap_host", "")}
        if name == "music":
            from . import music
            extra = {"installed": music.installed(cfg), "recommended": music.recommend()[1]}
        if name == "scan":
            from . import ocr
            extra = {"backend": ocr.backend() if ready else "-"}
        out.append({"name": name, **a, "help": router.ENGINE_HELP.get(name, ""), "ready": ready, **extra})
    return {"agents": out}
