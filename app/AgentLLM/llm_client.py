import os
from pathlib import Path
from typing import Dict, Iterable, List, Optional

try:
    from openai import OpenAI
except Exception:  # pragma: no cover - optional dependency
    OpenAI = None


def _load_env_file() -> None:
    for env_path in [Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env"]:
        if not env_path.exists():
            continue
        for line in env_path.read_text(encoding="utf-8").splitlines():
            text = line.strip()
            if not text or text.startswith("#") or "=" not in text:
                continue
            key, value = text.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
        break


_load_env_file()


class HelloAgentsLLM:
    def __init__(self, model: str = None, apiKey: str = None, baseUrl: str = None, timeout: int = None):
        self.model = model or os.getenv("LLM_MODEL_ID")
        apiKey = apiKey or os.getenv("LLM_API_KEY")
        baseUrl = baseUrl or os.getenv("LLM_BASE_URL")
        timeout = timeout or int(os.getenv("LLM_TIMEOUT", 60))

        self.enabled = bool(self.model and apiKey and baseUrl and OpenAI is not None)
        self.client = OpenAI(api_key=apiKey, base_url=baseUrl, timeout=timeout) if self.enabled else None

    def think(self, messages: List[Dict[str, str]], temperature: float = 0) -> Optional[str]:
        if not self.enabled or not self.client:
            return None
        try:
            response = self.client.chat.completions.create(model=self.model, messages=messages, temperature=temperature)
            return response.choices[0].message.content if response.choices else None
        except Exception:
            return None

    def stream(self, messages: List[Dict[str, str]], temperature: float = 0) -> Iterable[str]:
        if not self.enabled or not self.client:
            return
        try:
            response = self.client.chat.completions.create(model=self.model, messages=messages, temperature=temperature, stream=True)
            for chunk in response:
                if not chunk.choices:
                    continue
                content = chunk.choices[0].delta.content or ""
                if content:
                    yield content
        except Exception:
            return
