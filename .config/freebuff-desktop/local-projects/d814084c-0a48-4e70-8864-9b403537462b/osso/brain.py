"""Otak Osso: satu antarmuka, beberapa provider dengan fallback otomatis.

Urutan provider mengikuti urutan di .env (Gemini dulu). Kalau satu kena
kuota harian atau error jaringan, otak berikutnya yang menjawab.
"""

from __future__ import annotations

from typing import Protocol

import httpx

from .config import ProviderSpec, Settings


class BrainError(RuntimeError):
    """Kegagalan yang tidak bisa diselamatkan dengan pindah provider."""


class QuotaError(BrainError):
    """Kuota/limit habis - coba provider berikutnya."""


class Provider(Protocol):
    name: str

    def complete(
        self, system: str, messages: list[dict], temperature: float, max_tokens: int
    ) -> str: ...


class GeminiProvider:
    """Google Gemini API (free tier), REST langsung tanpa SDK."""

    BASE = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(self, api_key: str, models: list[str], timeout: float = 60.0) -> None:
        self.name = f"gemini/{models[0]}"
        self._key = api_key
        self._models = list(models)
        self._active = models[0]
        self._client = httpx.Client(timeout=timeout)

    def _payload(self, system: str, messages: list[dict], temperature: float, max_tokens: int) -> dict:
        contents = []
        for msg in messages:
            role = "model" if msg["role"] == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": msg["content"]}]})
        return {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
        }

    def complete(self, system: str, messages: list[dict], temperature: float, max_tokens: int) -> str:
        order = [self._active] + [m for m in self._models if m != self._active]
        last_error = ""
        payload = self._payload(system, messages, temperature, max_tokens)

        for model in order:
            url = f"{self.BASE}/models/{model}:generateContent"
            try:
                response = self._client.post(url, params={"key": self._key}, json=payload)
            except httpx.HTTPError as exc:
                raise QuotaError(f"gemini/{model}: jaringan bermasalah ({exc.__class__.__name__})") from exc

            if response.status_code == 404:
                last_error = f"gemini/{model}: model tidak tersedia untuk kunci ini"
                continue
            if response.status_code == 429:
                raise QuotaError(f"gemini/{model}: kuota harian/menit habis (HTTP 429)")
            if response.status_code in (401, 403):
                raise BrainError(
                    f"gemini: API key ditolak (HTTP {response.status_code}). "
                    "Cek GEMINI_API_KEY di .env."
                )
            if response.status_code >= 400:
                text = response.text.lower()
                if "quota" in text or "rate limit" in text:
                    raise QuotaError(f"gemini/{model}: kuota habis (HTTP {response.status_code})")
                raise BrainError(f"gemini/{model}: HTTP {response.status_code} {response.text[:300]}")

            self._active = model
            self.name = f"gemini/{model}"
            return self._extract(response.json())

        raise QuotaError(last_error or "gemini: tidak ada model yang bisa dipakai")

    @staticmethod
    def _extract(data: dict) -> str:
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "kosong")
            raise BrainError(f"gemini: tidak ada jawaban ({reason})")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(part.get("text", "") for part in parts).strip()
        if not text:
            finish = candidates[0].get("finishReason", "?")
            raise BrainError(f"gemini: jawaban kosong (finishReason={finish})")
        return text

    def available_models(self) -> list[str]:
        try:
            response = self._client.get(
                f"{self.BASE}/models", params={"key": self._key, "pageSize": 200}, timeout=20
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise BrainError(f"gemini: gagal membaca daftar model ({exc})") from exc
        names = []
        for item in response.json().get("models", []):
            methods = item.get("supportedGenerationMethods") or []
            if "generateContent" in methods:
                names.append(item.get("name", "").removeprefix("models/"))
        return sorted(names)


class OpenAICompatProvider:
    """Groq, OpenRouter, Ollama - semuanya memakai /chat/completions."""

    def __init__(self, label: str, api_key: str, base_url: str, models: list[str], timeout: float = 60.0) -> None:
        self.label = label
        self.name = f"{label.split(' ')[0].lower()}/{models[0]}"
        self._key = api_key
        self._base = base_url.rstrip("/")
        self._models = list(models)
        self._active = models[0]
        self._client = httpx.Client(timeout=timeout)

    def complete(self, system: str, messages: list[dict], temperature: float, max_tokens: int) -> str:
        order = [self._active] + [m for m in self._models if m != self._active]
        payload_messages = [{"role": "system", "content": system}] + [
            {"role": "user" if m["role"] == "user" else "assistant", "content": m["content"]}
            for m in messages
        ]
        last_error = ""

        for model in order:
            body = {
                "model": model,
                "messages": payload_messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            headers = {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"}
            text = ""
            missing = False
            # Dua percobaan: model reasoning (mis. recursive/flint di OpenRouter)
            # bisa menghabiskan seluruh jatah token untuk berpikir sehingga
            # "content" kosong dengan finish_reason "length". Percobaan kedua
            # memakai jatah lebih besar sebelum model dianggap rusak.
            for attempt in range(2):
                try:
                    response = self._client.post(
                        f"{self._base}/chat/completions", json=body, headers=headers
                    )
                except httpx.HTTPError as exc:
                    raise QuotaError(
                        f"{self.name}: jaringan bermasalah ({exc.__class__.__name__})"
                    ) from exc

                if response.status_code == 404:
                    last_error = f"{self.label}: model {model} tidak tersedia"
                    missing = True
                    break
                if response.status_code == 429:
                    raise QuotaError(f"{self.label}: kuota habis (HTTP 429)")
                if response.status_code in (401, 403):
                    raise BrainError(f"{self.label}: API key ditolak (HTTP {response.status_code})")
                if response.status_code >= 400:
                    raise BrainError(
                        f"{self.label}/{model}: HTTP {response.status_code} {response.text[:300]}"
                    )

                data = response.json()
                choices = data.get("choices") or []
                text = (
                    ((choices[0].get("message") or {}).get("content") or "").strip()
                    if choices
                    else ""
                )
                if text:
                    break
                if attempt == 0 and choices and choices[0].get("finish_reason") == "length":
                    body["max_tokens"] = max(body["max_tokens"] * 4, 1024)
                    continue
                break

            if missing:
                continue
            if not text:
                raise BrainError(f"{self.label}/{model}: jawaban kosong")
            self._active = model
            self.name = f"{self.label.split(' ')[0].lower()}/{model}"
            return text

        raise QuotaError(last_error or f"{self.label}: tidak ada model yang bisa dipakai")


class DemoProvider:
    """Jawaban palsu untuk menguji loop tanpa API key."""

    name = "demo"

    def complete(self, system: str, messages: list[dict], temperature: float, max_tokens: int) -> str:
        last = messages[-1]["content"] if messages else ""
        return (
            f"(mode demo) Saya mendengar Bos bilang: \"{last}\". "
            "Ini jawaban contoh karena belum ada API key, jadi otak asli belum aktif."
        )


class Brain:
    def __init__(self, providers: list[Provider], temperature: float, max_tokens: int) -> None:
        self._providers = providers
        self._temperature = temperature
        self._max_tokens = max_tokens
        self.last_provider = ""

    def chat(self, system: str, messages: list[dict]) -> str:
        if not self._providers:
            raise BrainError("Belum ada otak yang aktif. Isi GEMINI_API_KEY di .env.")
        errors: list[str] = []
        for provider in self._providers:
            try:
                answer = provider.complete(system, messages, self._temperature, self._max_tokens)
                self.last_provider = provider.name
                return answer
            except BrainError as exc:
                errors.append(str(exc))
                continue
        raise BrainError("Semua otak gagal menjawab:\n- " + "\n- ".join(errors))


def build_brain(settings: Settings, demo: bool = False) -> Brain:
    if demo:
        return Brain([DemoProvider()], settings.temperature, settings.max_tokens)

    providers: list[Provider] = []
    for spec in settings.providers:
        if spec.kind == "gemini":
            providers.append(GeminiProvider(spec.api_key, spec.models))
        else:
            providers.append(OpenAICompatProvider(spec.label, spec.api_key, spec.base_url, spec.models))
    return Brain(providers, settings.temperature, settings.max_tokens)


def describe_providers(settings: Settings) -> list[str]:
    lines = []
    for spec in settings.providers:
        lines.append(f"  - {spec.label}: {', '.join(spec.models)}")
    return lines or ["  (belum ada provider; isi GEMINI_API_KEY di .env)"]


def check_providers(settings: Settings) -> int:
    """Tes tiap provider dengan satu pertanyaan pendek. Kembalikan jumlah yang hidup."""
    alive = 0
    system = "Jawab hanya dengan satu kata: siap."
    for spec in settings.providers:
        if spec.kind == "gemini":
            provider: Provider = GeminiProvider(spec.api_key, spec.models)
        else:
            provider = OpenAICompatProvider(spec.label, spec.api_key, spec.base_url, spec.models)
        try:
            # 200 token, bukan 30: model reasoning menghabiskan jatah kecil untuk berpikir
            # lalu mengembalikan jawaban kosong, yang terlihat seperti provider rusak.
            answer = provider.complete(system, [{"role": "user", "content": "tes"}], 0.0, 200)
        except BrainError as exc:
            print(f"[GAGAL] {provider.name}: {exc}")
            continue
        alive += 1
        print(f"[OK]    {provider.name} -> {' '.join(answer.split())[:80]}")
    return alive
