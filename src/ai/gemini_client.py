"""Camada de resiliência para chamadas à API Gemini (retry com exponential backoff + fallback de modelos)."""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from src.config import (
    GEMINI_BACKOFF_SECONDS,
    GEMINI_MAX_MODELS,
    GEMINI_MAX_RETRIES,
    GEMINI_TIMEOUT_MS,
    GEMINI_TOTAL_BUDGET_SECONDS,
)

logger = logging.getLogger(__name__)


def criar_cliente_gemini(
    api_key: str,
    timeout_ms: int = GEMINI_TIMEOUT_MS,
) -> Any:
    """Cria `genai.Client` com timeout rígido (em milissegundos) e sem retries internos ocultos do SDK.

    No SDK `google-genai >= 3.8.0`, `HttpOptions.timeout` é em milissegundos e o cliente
    interno de Interactions executa até 4 retries silenciosos por padrão (`attempts=5`).
    Definir `retry_options={'attempts': 1}` devolve o controle total de tempo à nossa camada.
    """
    from google import genai

    return genai.Client(
        api_key=api_key,
        http_options={
            "timeout": int(timeout_ms),
            "retry_options": {"attempts": 1},
        },
    )

TRANSIENT_HTTP_CODES = {429, 500, 502, 503, 504}
AUTH_HTTP_CODES = {401, 403}

_TRANSIENT_MARKERS = (
    "503",
    "429",
    "500",
    "502",
    "504",
    "service_unavailable",
    "service unavailable",
    "high demand",
    "overloaded",
    "resource_exhausted",
    "rate limit",
    "too many requests",
    "temporarily unavailable",
    "timed out",
    "timeout",
    "deadline exceeded",
    "internal error",
)

_AUTH_MARKERS = (
    "401",
    "403",
    "api key not valid",
    "invalid api key",
    "api_key_invalid",
    "permission_denied",
    "unauthenticated",
    "unauthorized",
)


class GeminiResilientError(RuntimeError):
    """Erro amigável em português pronto para exibição ao usuário final."""

    def __init__(self, mensagem_usuario: str, *, detalhes_tecnicos: str = "") -> None:
        super().__init__(mensagem_usuario)
        self.detalhes_tecnicos = detalhes_tecnicos


def sanitizar_texto_erro(texto: str, api_key: str = "") -> str:
    """Remove chaves de API e credenciais antes de exibir detalhes técnicos na interface ou logs."""
    limpo = str(texto or "")
    if api_key and api_key.strip():
        limpo = limpo.replace(api_key.strip(), "[REDACTED_API_KEY]")
    # Mascara padrão oficial de chaves Google AI Studio (AIza...)
    limpo = re.sub(r"AIza[0-9A-Za-z_\-]{16,}", "[REDACTED_API_KEY]", limpo)
    # Mascara eventuais headers/querystrings de chave
    limpo = re.sub(r"(?i)(x-goog-api-key|api_key|key)\s*[:=]\s*['\"]?[^\s'\"&,}]+", r"\1=[REDACTED]", limpo)
    return limpo


def extrair_json_resposta(texto: str) -> str:
    """Remove cercas Markdown (```json ... ```) caso o modelo devolva JSON envolvido em bloco de código."""
    limpo = (texto or "").strip()
    if limpo.startswith("```"):
        limpo = re.sub(r"^```(?:json)?\s*", "", limpo, flags=re.IGNORECASE)
        limpo = re.sub(r"\s*```$", "", limpo)
    return limpo.strip()


def _extrair_status_code(exc: Exception) -> Optional[int]:
    for attr in ("status_code", "code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int):
            return val
    response = getattr(exc, "response", None)
    if response is not None:
        code = getattr(response, "status_code", None)
        if isinstance(code, int):
            return code
    return None


def eh_erro_autenticacao(exc: Exception) -> bool:
    """Identifica falhas definitivas de chave de API ou permissão."""
    code = _extrair_status_code(exc)
    if code in AUTH_HTTP_CODES:
        return True
    texto = str(exc).lower()
    return any(marker in texto for marker in _AUTH_MARKERS)


def eh_erro_transitorio(exc: Exception) -> bool:
    """Identifica erros transitórios elegíveis para retry e fallback de modelo (429/500/503/timeout)."""
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    code = _extrair_status_code(exc)
    if code in TRANSIENT_HTTP_CODES:
        return True
    texto = str(exc).lower()
    return any(marker in texto for marker in _TRANSIENT_MARKERS)


def montar_fila_modelos(
    modelo_principal: str,
    fallback_models: Sequence[str] = (),
) -> List[str]:
    """Monta a ordem deduplicada de modelos a tentar (principal primeiro, depois fallbacks)."""
    fila: List[str] = []
    for m in (modelo_principal, *fallback_models):
        limpo = (m or "").strip()
        if limpo and limpo not in fila:
            fila.append(limpo)
    return fila


def executar_interacao_com_resiliencia(
    *,
    client: Any,
    modelo_principal: str,
    fallback_models: Sequence[str],
    system_instruction: str,
    input_text: str,
    response_format: Dict[str, Any],
    max_retries: int = GEMINI_MAX_RETRIES,
    max_models: int = GEMINI_MAX_MODELS,
    base_delay_seconds: float = GEMINI_BACKOFF_SECONDS,
    total_budget_seconds: float = GEMINI_TOTAL_BUDGET_SECONDS,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Tuple[Any, str]:
    """Executa `client.interactions.create` com retry enxuto (1 retry), no máx. 2 modelos e orçamento rígido.

    Retorna `(interaction, modelo_efetivo)` indicando qual modelo respondeu com sucesso.
    """
    fila = montar_fila_modelos(modelo_principal, fallback_models)[: max(1, int(max_models))]
    if not fila:
        raise GeminiResilientError(
            "Nenhum modelo Gemini foi configurado. Verifique GEMINI_MODEL no arquivo .env."
        )

    deadline = time.monotonic() + total_budget_seconds
    ultimo_erro: Optional[Exception] = None
    erros_transitorios = 0

    for modelo in fila:
        if time.monotonic() >= deadline:
            print("[GEMINI] Orçamento máximo de tempo atingido antes do próximo modelo.", flush=True)
            break

        for tentativa in range(max_retries + 1):
            if tentativa > 0 and time.monotonic() >= deadline:
                break
            try:
                print(
                    f"[GEMINI] Chamando modelo '{modelo}' (tentativa {tentativa + 1}/{max_retries + 1})...",
                    flush=True,
                )
                interaction = client.interactions.create(
                    model=modelo,
                    system_instruction=system_instruction,
                    input=input_text,
                    store=False,
                    response_format=response_format,
                )
                if not getattr(interaction, "output_text", None):
                    raise RuntimeError("Resposta vazia retornada pela API do Gemini.")
                print(f"[GEMINI] Resposta recebida com sucesso de '{modelo}'.", flush=True)
                return interaction, modelo
            except Exception as exc:
                ultimo_erro = exc

                if eh_erro_autenticacao(exc):
                    raise GeminiResilientError(
                        "Chave da API do Google Gemini inválida ou sem permissão. "
                        "Confira o valor de GEMINI_API_KEY no arquivo .env (ou na barra lateral) "
                        "ou ative o Modo Demonstração (Mock).",
                        detalhes_tecnicos=str(exc),
                    ) from exc

                if eh_erro_transitorio(exc):
                    erros_transitorios += 1
                    if tentativa < max_retries:
                        espera = base_delay_seconds * (2 ** tentativa)
                        if time.monotonic() + espera < deadline:
                            logger.warning(
                                "Erro transitório no modelo %s (tentativa %d/%d). Aguardando %.1fs antes do retry.",
                                modelo,
                                tentativa + 1,
                                max_retries + 1,
                                espera,
                            )
                            print(
                                f"[GEMINI] Erro transitório em '{modelo}'. Retry em {espera:.1f}s...",
                                flush=True,
                            )
                            sleep_fn(espera)
                            continue
                    # Esgotou retries para este modelo -> avança para o próximo modelo de fallback
                    logger.warning(
                        "Modelo %s esgotou retries após erro transitório; tentando próximo modelo de fallback.",
                        modelo,
                    )
                    print(
                        f"[GEMINI] '{modelo}' indisponível após retries; avançando para fallback.",
                        flush=True,
                    )
                    break

                # Erro não transitório específico de modelo (ex: modelo não encontrado/indisponível na conta)
                texto_err = str(exc).lower()
                if any(k in texto_err for k in ("not found", "404", "not supported", "unsupported")):
                    break

                raise GeminiResilientError(
                    "Não foi possível concluir a chamada à API do Google Gemini no momento. "
                    "Tente novamente em instantes ou alterne para o Modo Demonstração (Mock) na barra lateral.",
                    detalhes_tecnicos=str(exc),
                ) from exc

    modelos_txt = ", ".join(fila)
    if erros_transitorios > 0 or time.monotonic() >= deadline:
        raise GeminiResilientError(
            f"Os modelos do Google Gemini ({modelos_txt}) estão temporariamente sobrecarregados ou "
            "demoraram além do tempo limite (503/429/timeout). "
            "Aguarde alguns segundos e tente novamente, troque o modelo na barra lateral ou ative o Modo Demonstração (Mock).",
            detalhes_tecnicos=str(ultimo_erro or "Tempo limite máximo da chamada Gemini atingido."),
        ) from ultimo_erro

    raise GeminiResilientError(
        f"Nenhum dos modelos configurados ({modelos_txt}) conseguiu responder nesta requisição. "
        "Verifique sua conexão/chave ou alterne para o Modo Demonstração (Mock) na barra lateral.",
        detalhes_tecnicos=str(ultimo_erro or ""),
    ) from ultimo_erro
