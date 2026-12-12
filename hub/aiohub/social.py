"""Social Media Content Planner agent (v2.9). DRAFTS ONLY: captions, threads, hashtags and weekly content calendars for X,
Instagram, TikTok, Facebook, LinkedIn and WhatsApp status. It never posts or logs in. Platform length limits are checked in code,
and finance/crypto promos are linted for misleading claims (guaranteed returns etc.). Refuses fake reviews, bot/astroturf campaigns and impersonation."""
import re
from . import agentkit, llm

LIMITS = {"x": 280, "twitter": 280, "instagram": 2200, "tiktok": 2200, "facebook": 63206, "linkedin": 3000, "whatsapp": 700, "threads": 500}
REFUSE = re.compile(r"\b(fake (reviews?|testimonials?|followers|engagement|accounts?|screenshots?)|bot (army|farm|accounts)|astroturf\w*|"
                    r"pretend(ing)? to be|impersonat\w+|pose as|sock ?puppets?|buy (followers|likes)|mass (dm|spam)|spam (people|everyone))\b", re.I)
RISKY = [(r"guaranteed?\s+(returns?|profits?|income)", "\"guaranteed returns\""), (r"risk[- ]?free", "\"risk-free\""),
         (r"double your (money|investment|crypto)", "\"double your money\""), (r"\d+\s*%\s*(daily|weekly|per day|a day|monthly) (returns?|profit)", "fixed % profit promise"),
         (r"can'?t lose|no risk|100% (safe|profit)", "no-risk claim"), (r"get rich (quick|fast)", "\"get rich quick\"")]
FIN = re.compile(r"\b(crypto|coin|token|forex|trading|invest\w*|exchange|bitcoin|btc|usdt|profit|returns?)\b", re.I)
PLAT_RE = r"(X|Twitter|Instagram|TikTok|Facebook|LinkedIn|WhatsApp|Threads)"


def platforms(text):
    found = [p for p in LIMITS if re.search(r"\b" + p + r"\b", text, re.I)]
    return list(dict.fromkeys("x" if p == "twitter" else p for p in found)) or ["x", "instagram"]


def lint(text):
    return [label for rx, label in RISKY if re.search(rx, text, re.I)]


def check_lengths(drafts_text):
    out = []
    for block in re.split(r"\n(?=\s*(?:#+\s*|\*\*)?" + PLAT_RE + r"\b)", "\n" + drafts_text, flags=re.I):
        m = re.match(r"\s*(?:#+\s*|\*\*)?" + PLAT_RE + r"\b[^\n]*\n(.*)", block, re.I | re.S)
        if m:
            p = m.group(1).lower()
            p = "x" if p == "twitter" else p
            n = len(m.group(2).strip())
            if n > LIMITS[p]:
                out.append(f"{m.group(1)} draft is {n} characters (limit {LIMITS[p]}): shorten it or post it as a thread")
    return out


def run(cfg, task, session, skill=None, req=None):
    t = task or ""
    if REFUSE.search(t):
        return {"text": "I won't help with fake reviews, fake engagement, bot or sock-puppet accounts, spam or impersonation. "
                        "I can write honest posts, real customer-story templates (with permission) or a growth plan instead.", "via": "guard", "model": "-"}
    plats = platforms(t)
    week = bool(re.search(r"\b(week|calendar|plan|schedule|month|\d+\s*(posts|days))\b", t, re.I))
    fin = bool(FIN.search(t))
    sys_p = ("You are a social media content planner. Write DRAFTS the user will review and post themselves. Be specific, energetic, honest. "
             f"Platforms: {', '.join(plats)}. Respect limits: " + ", ".join(f"{p} {LIMITS[p]} chars" for p in plats) + ". "
             "Start each draft with the platform name on its own line (e.g. 'X', 'Instagram'). Add 3-6 relevant hashtags and a call to action. "
             + ("Output a day-by-day calendar (Day, Platform, Hook, Draft, Visual idea, Best time to post in WAT). " if week else "Give 2 alternative drafts per platform. ")
             + ("This is financial/crypto content: never promise returns or say risk-free; include a short risk line such as "
                "'Crypto is volatile; only invest what you can afford to lose.' " if fin else ""))
    try:
        r = llm.complete(cfg, "social", [{"role": "system", "content": sys_p}, {"role": "user", "content": t}], max_tokens=1400 if week else 700)
    except Exception as e:
        return {"text": "The content planner needs the chat model: " + type(e).__name__, "via": "error", "model": "-"}
    drafts = r["text"].strip()
    warn = check_lengths(drafts)
    issues = list(dict.fromkeys(lint(drafts) + lint(t)))
    if issues:
        warn.append("misleading-claim check: remove " + ", ".join(issues) + " (regulators such as Nigeria's SEC treat these as red flags)")
    name = agentkit.save_text("social-plan" if week else "social-drafts", "md", drafts + ("\n\n---\nChecks:\n- " + "\n- ".join(warn) if warn else ""))
    txt = drafts + "\n\n" + ("Checks:\n- " + "\n- ".join(warn) + "\n" if warn else "Checks: length limits OK.\n") + \
        f"Drafts only: nothing was posted. Saved to {name}."
    return {"text": txt, "via": r.get("via", "local"), "model": r.get("model", "-"), "files_out": [name], "notes": warn}
