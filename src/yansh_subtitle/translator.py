from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Optional

from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from . import srt_utils
from .errors import ConfigError, DependencyMissing, TranslationError
from .srt_utils import SrtEntry, dumps, parse, parse_text


log = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.nextgen-beta.ica.ibm.com/ica/v1"

GLOSSARY = {
    "token": "token",
    "context window": "上下文窗口",
    "embedding": "嵌入",
    "fine-tuning": "微调",
    "inference": "推理",
    "agent": "智能体",
    "tool use": "工具调用",
    "prompt": "提示词",
    "Claude": "Claude",
    "Anthropic": "Anthropic",
    "MCP": "MCP",
}

_GLOSSARY_LINES = "\n".join(f"   - {k} → {v}" for k, v in GLOSSARY.items())

SYSTEM_PROMPT = f"""You are a professional subtitle translator for technical AI/LLM tutorial videos
(Anthropic, Claude, prompt engineering, agents). Translate English SRT entries
into natural, concise Simplified Chinese suitable for on-screen reading.

Rules:
1. Preserve every SRT entry's index and timestamp line EXACTLY. Do not merge,
   split, or reorder entries.
2. Output ONLY valid SRT — index, timestamp, Chinese text, blank line.
3. Keep each subtitle line short enough for on-screen reading (target ≤ 18
   Chinese characters per line; wrap with a single newline if longer).
4. Do not translate code identifiers, file names, CLI flags, or URLs.
5. Use these glossary mappings consistently:
{_GLOSSARY_LINES}
6. Match the tone of prior context entries when provided.
7. Return ONLY the translated SRT block. No commentary, no code fences.
"""


def _import_openai():
    try:
        import openai  # type: ignore

        return openai
    except ImportError as e:
        raise DependencyMissing("openai SDK not installed. Run: pip install openai") from e


def _resolve_base_url() -> str:
    base = (
        os.getenv("CLAUDE_BASE_URL")
        or os.getenv("ANTHROPIC_BASE_URL")
        or DEFAULT_BASE_URL
    )
    if not base.rstrip("/").endswith("/v1"):
        base = base.rstrip("/") + "/v1"
    return base


def _resolve_api_key() -> str:
    key = (
        os.getenv("CLAUDE_API_KEY")
        or os.getenv("ANTHROPIC_API_KEY")
        or os.getenv("ANTHROPIC_AUTH_TOKEN")
    )
    if not key:
        raise ConfigError(
            "API key not set. Put CLAUDE_API_KEY=... in .env, or:\n"
            "  PowerShell: $env:CLAUDE_API_KEY = '...'"
        )
    return key


def _build_client():
    openai = _import_openai()
    return openai.OpenAI(api_key=_resolve_api_key(), base_url=_resolve_base_url())


def _strip_code_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\n", "", text)
        text = re.sub(r"\n```\s*$", "", text)
    return text.strip()


def _format_timestamps_match(a: SrtEntry, b: SrtEntry) -> bool:
    return a.index == b.index and a.start == b.start and a.end == b.end


def _build_user_message(batch: list[SrtEntry], prev_tail: list[SrtEntry]) -> str:
    prev_block = dumps(prev_tail) if prev_tail else "(none)"
    batch_block = dumps(batch)
    return (
        "[Previous context — last translated entries, for tone consistency. Do not retranslate.]\n"
        f"{prev_block}\n"
        "[Translate the following English SRT entries to Simplified Chinese. Return SRT only.]\n"
        f"{batch_block}"
    )


def translate_file(
    en_srt: Path,
    zh_srt: Path,
    model: str = "claude-sonnet-4-6",
    batch_size: int = 50,
    workdir: Optional[Path] = None,
    resume: bool = False,
    verbose: bool = False,
) -> Path:
    client = _build_client()
    openai = _import_openai()

    en_entries = parse(en_srt)
    if not en_entries:
        raise TranslationError(f"empty SRT: {en_srt}")

    cache_dir = (workdir / "translated") if workdir else None
    if cache_dir:
        cache_dir.mkdir(parents=True, exist_ok=True)

    all_translated: list[SrtEntry] = []
    prev_tail: list[SrtEntry] = []

    total_batches = (len(en_entries) + batch_size - 1) // batch_size
    for i in range(0, len(en_entries), batch_size):
        batch_idx = i // batch_size + 1
        batch = en_entries[i : i + batch_size]
        cache_file = cache_dir / f"batch_{batch_idx:04d}.srt" if cache_dir else None

        if resume and cache_file and cache_file.exists():
            translated = parse(cache_file)
            log.info("[%d/%d] resume from cache (%d entries)", batch_idx, total_batches, len(translated))
        else:
            log.info("[%d/%d] translating %d entries...", batch_idx, total_batches, len(batch))
            translated = _translate_batch_with_retry(
                client, model, batch, prev_tail, openai, verbose
            )
            if cache_file:
                cache_file.write_text(dumps(translated), encoding="utf-8-sig")

        all_translated.extend(translated)
        prev_tail = translated[-3:]

    srt_utils.dump(all_translated, zh_srt)
    return zh_srt


def _translate_batch_with_retry(client, model, batch, prev_tail, openai, verbose):
    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=60, min=60, max=240),
        retry=retry_if_exception_type(
            (
                openai.RateLimitError,
                openai.APIConnectionError,
                openai.APITimeoutError,
                openai.InternalServerError,
            )
        ),
        reraise=True,
    )
    def _go():
        return _translate_batch(client, model, batch, prev_tail, verbose=verbose)

    try:
        return _go()
    except TranslationError as e:
        # Validation failure (wrong entry count / timestamp drift). Split & retry if possible.
        if len(batch) <= 5:
            raise
        half = len(batch) // 2
        log.warning("batch size %d failed (%s); splitting into %d + %d", len(batch), e, half, len(batch) - half)
        a = _translate_batch_with_retry(client, model, batch[:half], prev_tail, openai, verbose)
        b = _translate_batch_with_retry(client, model, batch[half:], a[-3:], openai, verbose)
        return a + b
    except openai.APIStatusError as e:
        raise TranslationError(f"API error: {e}") from e
    except openai.APIConnectionError as e:
        raise TranslationError(f"Network error: {e}") from e


def _translate_batch(client, model, batch, prev_tail, verbose=False, _retry_msg=None):
    user_text = _build_user_message(batch, prev_tail)
    if _retry_msg:
        user_text = f"{_retry_msg}\n\n{user_text}"

    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_text},
        ],
        max_tokens=8192,
        timeout=120,
    )

    if verbose and getattr(resp, "usage", None):
        u = resp.usage
        log.info(
            "  usage: prompt=%s completion=%s",
            getattr(u, "prompt_tokens", "?"),
            getattr(u, "completion_tokens", "?"),
        )

    text = resp.choices[0].message.content or ""
    text = _strip_code_fence(text)
    translated = parse_text(text)

    if len(translated) != len(batch):
        if _retry_msg is None:
            return _translate_batch(
                client,
                model,
                batch,
                prev_tail,
                verbose=verbose,
                _retry_msg=(
                    f"You returned {len(translated)} entries but the batch has "
                    f"{len(batch)}. Re-translate, preserving every SRT index and "
                    f"timestamp exactly as given."
                ),
            )
        raise TranslationError(
            f"model returned {len(translated)} entries, expected {len(batch)}"
        )

    for src, dst in zip(batch, translated):
        if not _format_timestamps_match(src, dst):
            if _retry_msg is None:
                return _translate_batch(
                    client,
                    model,
                    batch,
                    prev_tail,
                    verbose=verbose,
                    _retry_msg="You altered an SRT index or timestamp. Re-translate, preserving them exactly.",
                )
            raise TranslationError(
                f"timestamp/index mismatch at entry {src.index}: "
                f"got {dst.index} {dst.start}-->{dst.end}"
            )

    return translated
