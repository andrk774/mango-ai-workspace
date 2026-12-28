"""Read-only Ollama readiness; never pulls a model or starts inference."""
import json
import os
import urllib.request
from urllib.parse import urlsplit
import files


def status():
    base = os.getenv("OLLAMA_URL", "").rstrip("/")
    model = os.getenv("OLLAMA_MODEL", "qwen2.5-coder:0.5b")
    state = dict(model=model, state="not_configured", installed=None, loaded=None,
                 ttft_ms=None, generation_tested=False)
    if not base:
        return state
    url = urlsplit(base)
    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.query or url.fragment or url.path:
        return dict(state, state="invalid_configuration")
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), files.NoRedirect())
        results = []
        for path in ("/api/tags", "/api/ps"):
            with opener.open(base + path, timeout=4) as response:
                raw = response.read(262145)
                if len(raw) > 262144:
                    raise ValueError("oversize")
                rows = json.loads(raw)["models"]
                if not isinstance(rows, list):
                    raise ValueError("models")
                results.append(any(isinstance(r, dict) and (r.get("name") == model or r.get("model") == model) for r in rows))
        installed, loaded = results
        return dict(state, state="ready" if loaded else "installed" if installed else "not_installed", installed=installed, loaded=loaded)
    except (OSError, ValueError, KeyError, TypeError):
        return dict(state, state="unavailable")
