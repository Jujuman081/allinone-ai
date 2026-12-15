__version__ = "2.10.0"
CORE_ENGINES = ("brain", "research", "tools", "reasoning", "team", "translator", "scheduler", "screen",
                "data", "crypto", "budget", "social")              # v2.9: no download, always available
ADDON_ENGINES = ("coding", "documents", "vision", "voice", "image", "forex", "browser", "video", "editor",
                 "email", "meeting", "scan", "music")      # optional add-ons, loaded only on demand
ENGINES = CORE_ENGINES + ADDON_ENGINES
