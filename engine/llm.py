"""Thin wrappers around Gemini (bulk reading) and Claude (script writing)."""
import json
import time

from . import config


# ── Gemini ───────────────────────────────────────────────────────────────────
class Gemini:
    """Gemini client that fails over to the next API key on quota errors."""

    def __init__(self):
        config.require("GEMINI_API_KEYS", config.GEMINI_API_KEYS)
        from google import genai
        self._genai = genai
        self._keys = config.GEMINI_API_KEYS
        self._i = 0
        self._client = genai.Client(api_key=self._keys[0])
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0

    def _rotate(self) -> bool:
        if self._i + 1 >= len(self._keys):
            return False
        self._i += 1
        self._client = self._genai.Client(api_key=self._keys[self._i])
        print(f"   ↻ Gemini quota hit, switching to key #{self._i + 1}")
        return True

    def json(self, prompt: str, *, model: str | None = None, youtube_url: str | None = None,
             schema: dict | None = None, retries: int = 3):
        """Run a prompt and return parsed JSON. Optionally attach a YouTube video."""
        from google.genai import types, errors

        parts = []
        if youtube_url:
            parts.append(types.Part(file_data=types.FileData(file_uri=youtube_url)))
        parts.append(types.Part(text=prompt))

        cfg = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=schema,
            temperature=0.2,
            # Low resolution keeps video input ~3x cheaper; we mostly need audio + rough visuals.
            media_resolution=types.MediaResolution.MEDIA_RESOLUTION_LOW if youtube_url else None,
        )
        model = model or config.GEMINI_FAST_MODEL
        for attempt in range(retries):
            try:
                resp = self._client.models.generate_content(
                    model=model, contents=types.Content(role="user", parts=parts), config=cfg)
                self.calls += 1
                if resp.usage_metadata:
                    self.input_tokens += resp.usage_metadata.prompt_token_count or 0
                    self.output_tokens += resp.usage_metadata.candidates_token_count or 0
                return json.loads(resp.text)
            except errors.ClientError as e:
                if e.code == 429 and self._rotate():
                    continue
                if e.code == 429:
                    time.sleep(20 * (attempt + 1))
                    continue
                raise
            except errors.ServerError:
                time.sleep(5 * (attempt + 1))
            except json.JSONDecodeError:
                time.sleep(1)
        raise RuntimeError(f"Gemini call failed after {retries} attempts")

    def list_models(self):
        return [m.name for m in self._client.models.list()]


# ── Claude ───────────────────────────────────────────────────────────────────
def claude_write(system: str, user: str, *, effort: str = "high", max_tokens: int = 64000) -> tuple[str, object]:
    """Stream a long Claude response. The system prompt (style guide) is cached."""
    import anthropic

    client = anthropic.Anthropic()
    with client.beta.messages.stream(
        model=config.CLAUDE_MODEL,
        max_tokens=max_tokens,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # if the main model declines, the API retries on a fallback model
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral", "ttl": "1h"}}],
        output_config={"effort": effort},
        messages=[{"role": "user", "content": user}],
    ) as stream:
        msg = stream.get_final_message()
    if msg.stop_reason == "refusal":
        raise RuntimeError(f"Claude declined: {getattr(msg.stop_details, 'explanation', '')}")
    text = "".join(b.text for b in msg.content if b.type == "text")
    return text, msg.usage
