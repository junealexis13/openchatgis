"""LLM providers. The browser sends the key with each chat request.

Add a provider by appending to PROVIDERS. OpenAI-compatible hosts only need a
base URL. Official SDKs are used for Anthropic and Google.
"""

OPENAI_MODELS = [
    "gpt-6-luna",
    "gpt-6.1-terra",
    "gpt-6.1-sol",
    "gpt-6.2-sol",
    "gpt-6.2-astra",
]

ANTHROPIC_MODELS = [
    "claude-fable-5-2",
    "claude-opus-5-5",
    "claude-sonnet-5-5",
    "claude-haiku-5-5",
]

PROVIDERS = {
    "openai": {
        "label": "OpenAI",
        "default_model": "gpt-6.2-astra",
        "models": OPENAI_MODELS,
        "kind": "openai",
        "base_url": None,
    },
    "anthropic": {
        "label": "Anthropic",
        "default_model": "claude-opus-5-5",
        "models": ANTHROPIC_MODELS,
        "kind": "anthropic",
        "base_url": None,
    },
    "xai": {
        "label": "xAI",
        "default_model": "grok-4.6",
        "kind": "openai",
        "base_url": "https://api.x.ai/v1",
    },
    "google": {
        "label": "Google",
        "default_model": "gemini-3.5-flash",
        "kind": "google",
        "base_url": None,
    },
    "openrouter": {
        "label": "OpenRouter",
        "default_model": "openai/gpt-6-luna",
        "kind": "openai",
        "base_url": "https://openrouter.ai/api/v1",
    },
    "custom": {
        "label": "Custom",
        "default_model": "",
        "kind": "openai",
        "base_url": None,
    },
}


def public_providers():
    return [
        {
            "id": key,
            "label": spec["label"],
            "default_model": spec["default_model"],
            "models": list(spec.get("models") or []),
            "needs_base_url": key == "custom",
        }
        for key, spec in PROVIDERS.items()
    ]


def build_model(provider, model, api_key, base_url=None):
    if not (provider or "").strip():
        raise ValueError("Provider is required.")
    spec = PROVIDERS.get(provider)
    if spec is None:
        raise ValueError("Unknown provider.")
    chosen = (model or spec["default_model"] or "").strip()
    if not chosen:
        raise ValueError("Model name is required.")
    # A pasted key often includes a newline. httpx rejects that header and the
    # OpenAI client reports it as "Connection error."
    api_key = "".join((api_key or "").split())
    if not api_key:
        raise ValueError("API key is required.")

    if spec["kind"] == "anthropic":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(model=chosen, api_key=api_key, timeout=120, max_retries=1)

    if spec["kind"] == "google":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=chosen,
            google_api_key=api_key,
            timeout=120,
            max_retries=1,
        )

    from langchain_openai import ChatOpenAI

    if provider == "custom":
        url = (base_url or "").strip()
        if not url:
            raise ValueError("Custom provider needs a base URL.")
    else:
        url = spec.get("base_url")
    kwargs = {
        "model": chosen,
        "api_key": api_key,
        "timeout": 120,
        "max_retries": 1,
    }
    if url:
        kwargs["base_url"] = url
    return ChatOpenAI(**kwargs)
