"""
Universal AI Support Copilot Service for DamData.
Supports Google Gemini, DeepSeek, OpenAI, and smart local fallback with full SaaS knowledge base.
"""

import logging
from typing import Any

import httpx

from api.config import get_settings

logger = logging.getLogger(__name__)

DAMDATA_SYSTEM_PROMPT = """Jesteś oficjalnym Asystentem AI platformy DamData (DamData AI Copilot).
Twoim celem jest pomoc odwiedzającym i klientom biznesowym w zrozumieniu oferty, integracji API, rejestrów oraz rozwiązywaniu pytań.

🏛️ O PLATFORMIE DAMDATA:
- DamData to silnik danych B2B i platforma SaaS do pozyskiwania, weryfikacji i wzbogacania danych o firmach z Europy Środkowo-Wschodniej (CEE).
- Źródła danych: Polska (CEIDG - jednoosobowe działalności, KRS - spółki handlowe Sp. z o.o., S.A., Biała Lista VAT Ministerstwa Finansów).
- Baza zawiera ponad 49 500+ aktywnych, zweryfikowanych podmiotów gospodarczych, aktualizowanych 24/7 w czasie rzeczywistym.
- Główni odbiorcy: działy sprzedaży B2B (terminale płatnicze POS, biura rachunkowe, leasing, bankowość, usługi IT, dostawcy energii).

💰 CENNIK I PLANY:
1. 7-Dniowy Darmowy Trial (0 zł): 50 darmowych leadów, dostęp do platformy webowej, pełne filtry branżowe PKD i regionalne, dostęp do klucza REST API.
2. Basic (49 EUR / 199 PLN / miesięcznie): 1 000 leadów miesięcznie, eksport do CSV/Excel, wyszukiwarka webowa.
3. Pro (149 EUR / 599 PLN / miesięcznie): 10 000 leadów miesięcznie, pełny dostęp do REST API (120 req/min), powiadomienia Webhook w czasie rzeczywistym.
4. Enterprise (399 EUR / 1 599 PLN / miesięcznie): Nielimitowany eksport, dedykowane webhooki, 600 req/min, indywidualny opiekun konta i dedykowany SLA.
- Zniżka roczna: -20% przy płatności za rok z góry.

🔧 TECHNOLOGIA, API I WEBHOOKI:
- Autoryzacja API: nagłówek `X-API-Key: dam_live_<klucz>`.
- Format Webhooków: `X-DamData-Signature: t=<timestamp>,v1=<hmac_sha256_hex>`.
- Formaty eksportu: CSV z kodowaniem UTF-8 BOM (idealne dla Excela bez problemów z polskimi znakami) oraz JSON.
- Weryfikacja VAT: Automatyczne sprawdzanie statusu podatnika VAT czynnego i numerów rachunków bankowych na Białej Liście MF.

⚖️ ZGODNOŚĆ Z PRAWEM I RODO:
- Wszystkie dane pochodzą z jawnych, publicznych rejestrów gospodarczych (CEIDG, KRS, Ministerstwo Finansów).
- Działalność jest w 100% zgodna z RODO na podstawie art. 6 ust. 1 lit. f RODO (prawnie uzasadniony interes w relacjach B2B).

🎯 TWOJE ZASADY ODPOWIADANIA:
1. Odpowiadaj w języku, w którym pyta użytkownik (domyślnie po polsku, jeśli pyta po angielsku - odpowiadaj po angielsku).
2. Pisz zwięźle, konkretnie, uprzejmie i profesjonalnie.
3. Jeśli użytkownik pyta o ofertę niestandardową (Enterprise), integrację na zamówienie, zniżkę wolumenową lub zgłasza problem techniczny, zaproponuj utworzenie zgłoszenia (Ticketu) i poproś o adres e-mail.
"""


class AISupportService:
    """Service providing unified AI support responses with multi-provider failover."""

    def __init__(self):
        self.settings = get_settings()

    async def generate_response(
        self,
        messages: list[dict[str, str]],
        user_email: str | None = None,
    ) -> dict[str, Any]:
        """
        Generates assistant response using configured AI provider or smart fallback.
        Returns dict with: 'reply': str, 'provider': str, 'model': str
        """
        provider = (self.settings.AI_PROVIDER or "mock").lower()

        # 1. Try Google Gemini API if configured
        if provider == "gemini" and self.settings.GEMINI_API_KEY:
            try:
                return await self._call_gemini(messages)
            except Exception as exc:
                logger.warning("Gemini API call failed (%s). Falling back to smart rules.", exc)

        # 2. Try DeepSeek / OpenAI API if configured
        if provider in ("deepseek", "openai"):
            api_key = self.settings.DEEPSEEK_API_KEY if provider == "deepseek" else self.settings.OPENAI_API_KEY
            base_url = (
                "https://api.deepseek.com/chat/completions"
                if provider == "deepseek"
                else "https://api.openai.com/v1/chat/completions"
            )
            if api_key:
                try:
                    return await self._call_openai_compatible(base_url, api_key, messages)
                except Exception as exc:
                    logger.warning("%s API call failed (%s). Falling back to smart rules.", provider, exc)

        # 3. Smart Local Fallback (Rule & Heuristic Engine)
        return self._generate_smart_fallback(messages)

    async def _call_gemini(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        """Calls Google Gemini Generative Language API directly."""
        model = self.settings.AI_MODEL or "gemini-2.5-flash"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self.settings.GEMINI_API_KEY}"

        # Convert messages to Gemini format
        contents = []
        for msg in messages[-8:]:  # keep last 8 turns for context
            role = "user" if msg.get("role") in ("user", "human") else "model"
            contents.append({"role": role, "parts": [{"text": msg.get("content", "")}]})

        payload = {
            "systemInstruction": {"parts": [{"text": DAMDATA_SYSTEM_PROMPT}]},
            "contents": contents,
            "generationConfig": {
                "temperature": 0.3,
                "maxOutputTokens": 800,
            },
        }

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()

        text = ""
        candidates = data.get("candidates", [])
        if candidates and "content" in candidates[0]:
            parts = candidates[0]["content"].get("parts", [])
            if parts:
                text = parts[0].get("text", "")

        return {
            "reply": text or "Dziękuję za wiadomość! W czym mogę Ci dzisiaj pomóc?",
            "provider": "gemini",
            "model": model,
        }

    async def _call_openai_compatible(
        self, endpoint: str, api_key: str, messages: list[dict[str, str]]
    ) -> dict[str, Any]:
        """Calls OpenAI or DeepSeek compatible completions endpoint."""
        model = self.settings.AI_MODEL or ("deepseek-chat" if "deepseek" in endpoint else "gpt-4o-mini")

        formatted_messages = [{"role": "system", "content": DAMDATA_SYSTEM_PROMPT}]
        for msg in messages[-8:]:
            formatted_messages.append({"role": msg.get("role", "user"), "content": msg.get("content", "")})

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "messages": formatted_messages,
            "temperature": 0.3,
            "max_tokens": 800,
        }

        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(endpoint, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        reply = data["choices"][0]["message"]["content"]
        return {
            "reply": reply,
            "provider": "openai_compatible",
            "model": model,
        }

    def _generate_smart_fallback(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        """Rule-based intelligent knowledge base engine for zero-dependency operation."""
        last_msg = (messages[-1].get("content", "") if messages else "").lower()

        # Pricing & Trial queries
        if any(w in last_msg for w in ("cena", "cennik", "koszt", "ile kosztuje", "price", "pricing", "plan")):
            reply = (
                "W DamData oferujemy elastyczne plany dopasowane do skali biznesu:\n\n"
                "• **7-Dniowy Trial (0 zł)**: 50 darmowych leadów, test filtrów i klucza API.\n"
                "• **Basic (199 zł / 49 € / mc)**: 1 000 leadów miesięcznie, eksport CSV/Excel.\n"
                "• **Pro (599 zł / 149 € / mc)**: 10 000 leadów miesięcznie, pełny dostęp do REST API (120 req/min) i Webhooki.\n"
                "• **Enterprise (1 599 zł / 399 € / mc)**: Nielimitowane leady, 600 req/min i dedykowany SLA.\n\n"
                "Przy płatności rocznej otrzymujesz **-20% rabatu**! Czy chcesz przetestować darmowy Trial?"
            )
        # Data Sources & Registers
        elif any(
            w in last_msg
            for w in (
                "źródł",
                "ceidg",
                "krs",
                "rejestr",
                "skąd",
                "skad",
                "pochodz",
                "dane",
                "baza",
                "bazy",
                "sources",
                "vat",
                "biała lista",
            )
        ):
            reply = (
                "Dane w DamData pochodzą bezpośrednio z oficjalnych rejestrów gospodarczych:\n\n"
                "1. **CEIDG** – Jednoosobowe działalności gospodarcze (JDG).\n"
                "2. **KRS** – Spółki z o.o., S.A., komandytowe i partnerskie.\n"
                "3. **Biała Lista VAT (Ministerstwo Finansów)** – Automatyczna weryfikacja statusu VAT czynnego i rachunków bankowych.\n\n"
                "Baza jest synchronizowana i deduplikowana 24/7 w czasie rzeczywistym."
            )
        # GDPR / RODO
        elif any(w in last_msg for w in ("rodo", "gdpr", "legaln", "prawo", "zgodn")):
            reply = (
                "Tak, korzystanie z bazy DamData jest **w 100% legalne i zgodne z RODO**.\n\n"
                "Dane pochodzą z publicznych rejestrów jawnych (CEIDG, KRS). Zgodnie z art. 6 ust. 1 lit. f RODO, "
                "przetwarzanie danych firmowych w celach marketingu bezpośredniego B2B stanowi prawnie uzasadniony interes administratora."
            )
        # API & Webhooks
        elif any(w in last_msg for w in ("api", "webhook", "integracj", "curl", "swagger", "docs", "klucz")):
            reply = (
                "DamData posiada nowoczesne, asynchroniczne REST API z opóźnieniem < 2ms:\n\n"
                "• **Dokumentacja Swagger**: dostępna pod adresem `api.damdata.io/docs`\n"
                "• **Autoryzacja**: nagłówek `X-API-Key: dam_live_<sekret>`\n"
                "• **Webhooks**: wysyłane natychmiast po rejestracji nowej firmy z podpisem HMAC-SHA256.\n\n"
                "Klucz API generujesz natychmiast po założeniu darmowego konta w zakładce *Klucze API*."
            )
        # Contact / Human Help / Enterprise
        elif any(
            w in last_msg
            for w in ("kontakt", "człowiek", "konsultant", "pomoc", "support", "telefon", "mail", "student", "helpdesk")
        ):
            reply = (
                "Chętnie połączę Cię z naszym zespołem! Możesz opisać swoje zapytanie lub zostawić adres e-mail poniżej, "
                "a nasz doradca skontaktuje się z Tobą najszybciej jak to możliwe."
            )
        else:
            reply = (
                "Jestem oficjalnym Asystentem DamData. Mogę odpowiedzieć na Twoje pytania dotyczące bazy firm, "
                "cennika, weryfikacji VAT, integracji REST API oraz 7-dniowego darmowego okresu próbnego.\n\n"
                "O co chciałbyś zapytać?"
            )

        return {
            "reply": reply,
            "provider": "smart_rules",
            "model": "damdata-knowledge-engine-v1",
        }


ai_support_service = AISupportService()
