PLANETS = {
    "trust": {
        "name": "Trust", "tagline": "Evidence-based security grades for MCP servers and agent tools.",
        "headline": "Know what an agent tool can do before you install it.",
        "lede": "Paste the tool list of an MCP server. Trust reads every description and shows hidden instructions, "
                "shell access and credential reads, with the exact text that triggered each one.",
        "action": ("Check a server", "/check"), "second": ("How grades work", "/methodology"),
        "theme": {"default": "dark", "css": "/static/themes/trust/theme.css?v=13", "mark": "/static/themes/trust/mark.svg",
                  "preload": ["/static/themes/trust/fonts/ibm-plex-sans-latin.woff2"]},
        "steps": [("Paste the tool list", "Copy the JSON your server returns for tools/list."),
                  ("Every description is read", "Rules look for hidden instructions, tool shadowing, invisible "
                                                "characters and risky capabilities."),
                  ("See each finding", "Each one comes with its severity and the exact text. Nothing you paste is "
                                       "stored.")],
    },
    "radar": {
        "name": "Radar", "tagline": "What changed in AI engineering, and whether it breaks your stack.",
        "headline": "What changed in my AI libraries, and will it break my code?",
        "lede": "Set the version you use. Radar compares it with the latest one. On the radar, closer to the centre means "
                "more can break.",
        "action": ("Check my code", "/upgrade"),
        "theme": {"default": "light", "css": "/static/themes/radar/theme.css?v=11", "mark": "/static/themes/radar/mark.svg",
                  "preload": ["/static/themes/radar/fonts/barlow-500.woff2", "/static/themes/radar/fonts/barlow-700.woff2"]},
        "steps": [("Give Radar your versions", "A dependency file, a GitHub repo, or pick them by hand."),
                  ("Versions are compared", "Your versions are matched against every release Radar has compared."),
                  ("See what breaks", "Removed names, changed parameters and security advisories, release by release.")],
    },
    "blueprints": {
        "name": "Blueprints", "tagline": "Linted, living reference architectures for agentic systems.",
        "headline": "Start your AI agent from a checked, priced design.",
        "lede": "Reference architectures for AI agents. Each one passes a linter, comes with a monthly cost "
                "estimate and is updated when the tools it relies on change.",
        "action": ("Find one for my case", "/finder"), "second": ("Design one for me", "/architect"),
        "theme": {"default": "light", "css": "/static/themes/blueprints/theme.css?v=11", "mark": "/static/themes/blueprints/mark.svg",
                  "preload": ["/static/themes/blueprints/fonts/manrope-latin.woff2"]},
        "steps": [("Describe your case", "Answer a few questions about the task, its risk and its volume."),
                  ("Get matching blueprints", "Each shows its topology, required controls, failure modes and cost "
                                              "per month."),
                  ("Compare or design", "Put two side by side, or describe your own system and have it designed, "
                                        "priced and checked.")],
    },
}
