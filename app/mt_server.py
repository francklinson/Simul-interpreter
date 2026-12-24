"""Small HTTP service around the local Hy-MT2 translation model.

The ASR/TTS runtime needs transformers 4.57.x while Hy-MT2 needs 5.6+.
Running translation in its own process keeps both stacks isolated and lets
the model stay resident on the GPU.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import torch
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .languages import LANGUAGES, is_chinese_related

logging.basicConfig(
    level=os.environ.get("SIMUL_LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("simul.mt")

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = ROOT / "models" / "Hy-MT2-1.8B"
MT_BACKEND = os.environ.get("SIMUL_MT_BACKEND", "transformers").strip().lower()
OLLAMA_URL = os.environ.get("SIMUL_MT_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("SIMUL_MT_OLLAMA_MODEL", "simul-hy-mt2-7b-q4")
MAX_INPUT_CHARS = int(os.environ.get("SIMUL_MT_MAX_CHARS", "8000") or 8000)
REQUEST_TIMEOUT_SECONDS = float(
    os.environ.get("SIMUL_MT_TIMEOUT_SECONDS", "60") or 60
)
MAX_NEW_TOKENS = max(1, int(os.environ.get("SIMUL_MT_MAX_NEW_TOKENS", "1024") or 1024))


def _max_new_for_input(input_len: int) -> int:
    """Cap generation by the configured limit and a simple input-length budget."""
    return max(1, min(MAX_NEW_TOKENS, max(128, input_len * 2 + 64)))


class GlossaryTerm(BaseModel):
    source: str = Field(min_length=1, max_length=200)
    target: str = Field(min_length=1, max_length=200)


class TranslateRequest(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_INPUT_CHARS)
    source_lang: str = Field(default="auto", max_length=32)
    target_lang: str = Field(max_length=32)
    context: str | None = Field(default=None, max_length=4000)
    glossary: list[GlossaryTerm] | None = Field(default=None, max_length=50)


def _validate_languages(source_lang: str | None, target_lang: str) -> tuple[str, str]:
    source = (source_lang or "auto").strip() or "auto"
    target = (target_lang or "").strip()
    if source != "auto" and source not in LANGUAGES:
        raise ValueError(f"Unsupported source language: {source}")
    if target not in LANGUAGES:
        raise ValueError(f"Unsupported target language: {target}")
    return source, target


class Translator:
    def __init__(self) -> None:
        self.model_path = Path(os.environ.get("SIMUL_MT_MODEL", str(DEFAULT_MODEL)))
        self._model: Any = None
        self._tokenizer: Any = None
        self._lock = threading.Lock()
        self.ready = False
        self.load_seconds: float | None = None
        self.error: str | None = None

    @staticmethod
    def _prompt(
        text: str,
        source_code: str,
        target_code: str,
        *,
        context: str = "",
        glossary: list[GlossaryTerm] | None = None,
    ) -> str:
        info = LANGUAGES[target_code]
        if not info.mt_zh or not info.mt_en:
            raise ValueError(f"Unsupported target language: {target_code}")
        # Hy-MT2 supports both instruction languages.  Use Chinese instructions
        # whenever the pair involves Chinese (including Cantonese).
        use_chinese = is_chinese_related(source_code) or is_chinese_related(target_code)
        term_block = ""
        if glossary:
            if use_chinese:
                term_block = "参考下面的翻译：\n" + "\n".join(
                    f"{term.source} 翻译成 {term.target}" for term in glossary
                )
            else:
                term_block = "Reference the following translations:\n" + "\n".join(
                    f"{term.source} translates to {term.target}" for term in glossary
                )
        context = (context or "").strip()
        target = info.mt_zh if use_chinese else info.mt_en
        if context and term_block:
            if use_chinese:
                return (
                    f"【背景信息】\n{context}\n\n{term_block}\n"
                    f"请结合背景信息并参考上面的术语，将以下文本翻译为{target}，"
                    f"只需要输出翻译后的结果，不要额外解释：\n\n{text}"
                )
            return (
                f"[Background Information]\n{context}\n\n{term_block}\n\n"
                f"Please translate the following text into {target}, taking the "
                "provided background information and terminology into consideration. "
                "Only output the translated result without any additional explanation:"
                f"\n\n{text}"
            )
        if term_block:
            if use_chinese:
                return (
                    f"{term_block}\n将以下文本翻译为{target}，"
                    f"注意只需要输出翻译后的结果，不要额外解释：\n\n{text}"
                )
            return (
                f"{term_block}\n\nTranslate the following text into {target}. "
                "Note that you must ONLY output the translated result without "
                f"any additional explanation:\n\n{text}"
            )
        if context:
            if use_chinese:
                return (
                    f"【背景信息】\n{context}\n\n请结合背景信息将以下文本翻译为{target}。"
                    f"\n\n【待翻译文本】\n{text}"
                )
            return (
                f"[Background Information]\n{context}\n\n"
                f"Please translate the following text into {target}, taking the "
                "provided background information into consideration."
                f"\n\n[Source Text]\n{text}"
            )
        if use_chinese:
            return (
                f"将以下文本翻译为{target}，注意只需要输出翻译后的结果，"
                f"不要额外解释：\n\n{text}"
            )
        return (
            f"Translate the following text into {target}. "
            "Note that you should only output the translated result without any "
            f"additional explanation:\n\n{text}"
        )

    @staticmethod
    def _clean_output(text: str) -> str:
        text = text.strip()
        # Remove a wrapping pair of ASCII or CJK quotes if the model added one.
        pairs = [('"', '"'), ("“", "”"), ("「", "」"), ("『", "』")]
        for left, right in pairs:
            if len(text) > 1 and text.startswith(left) and text.endswith(right):
                inner = text[1:-1].strip()
                if inner:
                    text = inner
                    break
        return text

    def load(self) -> None:
        log.info("loading Hy-MT2 from %s", self.model_path)
        started = time.perf_counter()
        try:
            from transformers import AutoModelForCausalLM, AutoTokenizer

            self._tokenizer = AutoTokenizer.from_pretrained(
                str(self.model_path), trust_remote_code=True
            )
            self._model = AutoModelForCausalLM.from_pretrained(
                str(self.model_path),
                dtype=torch.bfloat16,
                device_map="auto",
                trust_remote_code=True,
            )
            self._model.eval()
            self.load_seconds = time.perf_counter() - started
            self.ready = True
            self.error = None
            log.info("Hy-MT2 ready in %.1fs", self.load_seconds)
        except Exception as exc:  # noqa: BLE001
            self.ready = False
            self.error = str(exc)
            log.exception("failed to load Hy-MT2 from %s", self.model_path)

    def info(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "model": self.model_path.name,
            "load_seconds": self.load_seconds,
            "device": str(getattr(self._model, "device", "unknown")),
            "backend": "transformers",
            "error": self.error or None,
        }

    online_model = os.environ.get("SIMUL_MT_SAMPLING", "1").lower() not in {
        "0", "false", "no", "off",
    }

    def translate(
        self,
        text: str,
        source_code: str,
        target_code: str,
        *,
        context: str = "",
        glossary: list[GlossaryTerm] | None = None,
    ) -> tuple[str, str]:
        if not self.ready or self._model is None or self._tokenizer is None:
            raise RuntimeError("Translation model is not loaded")
        if target_code not in LANGUAGES:
            raise ValueError(f"Unsupported target language: {target_code}")
        source_code = source_code or "auto"
        prompt = self._prompt(
            text,
            source_code,
            target_code,
            context=context,
            glossary=glossary,
        )
        rendered = self._tokenizer.apply_chat_template(
            [{"role": "user", "content": prompt}],
            add_generation_prompt=True,
            tokenize=False,
        )
        inputs = self._tokenizer(rendered, return_tensors="pt").to(self._model.device)
        input_len = int(inputs["input_ids"].shape[-1])
        max_new = _max_new_for_input(input_len)
        kwargs: dict[str, Any] = {
            "max_new_tokens": max_new,
            "pad_token_id": self._tokenizer.eos_token_id,
        }
        if self.online_model:
            kwargs.update(
                do_sample=True,
                temperature=0.7,
                top_p=0.6,
                top_k=20,
                repetition_penalty=1.05,
            )
        else:
            kwargs.update(do_sample=False, repetition_penalty=1.05)
        from transformers import StoppingCriteria, StoppingCriteriaList

        class _Deadline(StoppingCriteria):
            def __init__(self, deadline: float) -> None:
                self.deadline = deadline

            def __call__(self, input_ids: Any, scores: Any, **kwargs: Any) -> bool:
                return time.monotonic() >= self.deadline

        deadline = time.monotonic() + REQUEST_TIMEOUT_SECONDS
        kwargs["stopping_criteria"] = StoppingCriteriaList([_Deadline(deadline)])
        with self._lock, torch.inference_mode():
            generated = self._model.generate(**inputs, **kwargs)
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"translation exceeded {REQUEST_TIMEOUT_SECONDS:.0f}s deadline"
            )
        new_tokens = generated[0, input_len:]
        output = self._tokenizer.decode(new_tokens, skip_special_tokens=True)
        return self._clean_output(output), prompt


class OllamaTranslator:
    """Talk to an already-running Ollama server using the official Hy-MT2 GGUF."""

    def __init__(self) -> None:
        self.model = OLLAMA_MODEL
        self.base_url = OLLAMA_URL
        self._client = httpx.Client(
            timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS, connect=3.0)
        )
        self._lock = threading.Lock()
        self.ready = False
        self.load_seconds: float | None = None
        self.error: str | None = None

    def load(self) -> None:
        started = time.perf_counter()
        try:
            if not self._available():
                raise RuntimeError(f"Ollama model {self.model!r} not available")
            self.ready = True
            self.error = None
            self.load_seconds = time.perf_counter() - started
            log.info(
                "Ollama MT backend ready model=%s url=%s",
                self.model,
                self.base_url,
            )
        except Exception as exc:  # noqa: BLE001
            self.ready = False
            self.error = str(exc)
            log.error("Ollama MT backend unavailable: %s", exc)

    def _available(self) -> bool:
        try:
            response = self._client.get(
                f"{self.base_url}/api/tags", timeout=2.0
            )
            response.raise_for_status()
            models = response.json().get("models", [])
            available = {
                str(item.get("name") or "")
                for item in models
                if isinstance(item, dict)
            }
            return any(
                name == self.model or name.startswith(f"{self.model}:")
                for name in available
            )
        except Exception:  # noqa: BLE001
            return False

    def info(self) -> dict[str, Any]:
        # Refresh readiness so a stopped/restarted Ollama server does not leave
        # the gateway advertising a healthy MT backend after it becomes down.
        previous = self.ready
        self.ready = self._available()
        if self.ready:
            self.error = None
        elif not self.error or previous:
            self.error = f"Ollama model {self.model!r} is not available at {self.base_url}"
        return {
            "ready": self.ready,
            "model": self.model,
            "load_seconds": self.load_seconds,
            "device": "ollama",
            "backend": "ollama",
            "url": self.base_url,
            "error": self.error or None,
        }

    def translate(
        self,
        text: str,
        source_code: str,
        target_code: str,
        *,
        context: str = "",
        glossary: list[GlossaryTerm] | None = None,
    ) -> tuple[str, str]:
        if not self.ready and not self._available():
            raise RuntimeError("Ollama translation backend is not ready")
        self.ready = True
        if target_code not in LANGUAGES:
            raise ValueError(f"Unsupported target language: {target_code}")
        source_code = source_code or "auto"
        prompt = Translator._prompt(
            text,
            source_code,
            target_code,
            context=context,
            glossary=glossary,
        )
        options: dict[str, Any] = {"num_predict": MAX_NEW_TOKENS}
        if Translator.online_model:
            options.update(
                temperature=0.7,
                top_p=0.6,
                top_k=20,
                repeat_penalty=1.05,
            )
        else:
            options.update(temperature=0.0, top_p=1.0, top_k=1, repeat_penalty=1.05)
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            # Keep the GGUF resident so the first user after an idle period
            # does not pay the multi-second model load cost.
            "keep_alive": -1,
            "options": options,
        }
        try:
            with self._lock:
                response = self._client.post(
                    f"{self.base_url}/api/generate", json=payload
                )
        except httpx.TimeoutException as exc:
            self.ready = False
            self.error = f"Ollama translation timed out after {REQUEST_TIMEOUT_SECONDS:.0f}s"
            raise TimeoutError(self.error) from exc
        except Exception as exc:  # noqa: BLE001
            self.ready = False
            self.error = str(exc)
            raise
        if response.status_code >= 400:
            self.error = f"Ollama error ({response.status_code}): {response.text[:300]}"
            raise RuntimeError(self.error)
        data = response.json()
        if data.get("error"):
            self.error = f"Ollama error: {data['error']}"
            raise RuntimeError(self.error)
        self.error = None
        output = self._clean_output(str(data.get("response") or ""))
        return output, prompt

    @staticmethod
    def _clean_output(text: str) -> str:
        text = Translator._clean_output(text)
        # Quantized Hy-MT2 GGUF runs occasionally emit malformed or truncated
        # control-token variants at the end of a translation.  They are not
        # translatable text and must not leak into subtitles or TTS.
        text = re.sub(
            r"<[^<>\n]{0,80}hy[ _-]?(?:end|assistant|user|begin|place|suggested)"
            r"[^<>\n]{0,80}(?:>|$)",
            "",
            text,
            flags=re.IGNORECASE,
        )
        text = re.sub(r"</?suggested_response>", "", text, flags=re.IGNORECASE)
        text = re.sub(r"<｜[^｜\n]*｜>", "", text)
        text = re.sub(r"<\|[^<>\n]*\|>", "", text)
        return text.strip()


translator: Translator | OllamaTranslator = (
    OllamaTranslator() if MT_BACKEND == "ollama" else Translator()
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, translator.load)
    yield
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


app = FastAPI(title="Local speech interpreter MT service", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, Any]:
    return translator.info()


@app.post("/translate")
def translate(request: TranslateRequest) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        source_code, target_code = _validate_languages(
            request.source_lang, request.target_lang
        )
        text, prompt = translator.translate(
            request.text.strip(),
            source_code,
            target_code,
            context=request.context or "",
            glossary=request.glossary,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except TimeoutError as exc:
        log.warning("translation timed out: %s", exc)
        raise HTTPException(status_code=504, detail="翻译超时，请缩短文本或重试。") from exc
    except Exception as exc:  # noqa: BLE001 - translate into a useful API error
        log.exception("translation failed")
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    if not text:
        raise HTTPException(status_code=502, detail="翻译模型返回了空结果")
    return {
        "text": text,
        "target_lang": target_code,
        "source_lang": source_code,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
        "prompt": prompt,
    }


def main() -> None:
    import uvicorn

    host = os.environ.get("SIMUL_MT_HOST", "127.0.0.1")
    port = int(os.environ.get("SIMUL_MT_PORT", "8002"))
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
