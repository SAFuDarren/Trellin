"""Resolve a trusted on-device Ollama completion route without sending project data."""

import re

from research_multiplier.model_adapters import ModelConfig
from research_multiplier.models.model_errors import ModelFailure
from research_multiplier.models.model_http import post_json


HOST = "127.0.0.1"
PORT = 11434
URL = f"http://{HOST}:{PORT}"
_TIMEOUT = 2
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,248}")
_CLOUD_NAME = re.compile(r"(^|[-:/])cloud($|[-:/])", re.IGNORECASE)


def selector(name):
    if not isinstance(name, str) or not _NAME.fullmatch(name) or name.endswith(":local") or _CLOUD_NAME.search(name):
        return None
    return f"{name}:local"


def configuration(name, *, url=None, send=None):
    """Check the exact local selector before authorizing content for this route."""
    model = selector(name)
    if model is None:
        return None
    endpoint = URL if url is None else url
    # Let ModelConfig reject an invalid endpoint before the metadata probe.
    try:
        ModelConfig("ollama-native", model, "ollama", endpoint, private=True)
        probe = post_json if send is None else send
        details = probe(f"{endpoint}/api/show", {"model": model}, {}, _TIMEOUT, use_proxy=False)
        if not isinstance(details, dict):
            return None
        capabilities = details.get("capabilities")
        model_details = details.get("details")
        family = model_details.get("family") if isinstance(model_details, dict) else None
        if (not isinstance(capabilities, list) or "completion" not in capabilities
                or details.get("remote_host") or details.get("remote_model")
                or not isinstance(family, str) or not family.strip()):
            return None
        return ModelConfig("ollama-native", model, family, endpoint, private=True)
    except ModelFailure:
        return None
