"""Testes de resiliência da camada Gemini (retry com exponential backoff + fallback automático de modelo)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

import pytest

from src.ai.advisor import GeradorParecerAnalitico
from src.ai.categorizer import CategorizadorProdutos, higienizar_descricao_para_llm
from src.ai.gemini_client import (
    GeminiResilientError,
    criar_cliente_gemini,
    executar_interacao_com_resiliencia,
    extrair_json_resposta,
    sanitizar_texto_erro,
)
from src.database.db import DatabaseManager
from src.models.schemas import ItemExtraido, NotaExtraida, ResumoAgregadoIA


class _FakeServiceUnavailableError(RuntimeError):
    """Simula erro HTTP 503 service_unavailable da API Gemini."""

    def __init__(self, model: str) -> None:
        self.status_code = 503
        super().__init__(
            f"Error code: 503 - {{'error': {{'message': '{model} is currently experiencing high demand...', "
            "'code': 'service_unavailable'}}"
        )


class _FakeRateLimitError(RuntimeError):
    """Simula erro HTTP 429 rate limit da API Gemini."""

    def __init__(self) -> None:
        self.status_code = 429
        super().__init__("Error code: 429 - RESOURCE_EXHAUSTED")


class _FakeAuthError(RuntimeError):
    """Simula erro HTTP 401/403 de chave inválida."""

    def __init__(self) -> None:
        self.status_code = 401
        super().__init__("Error code: 401 - API_KEY_INVALID")


def test_retry_com_exponential_backoff_recupera_no_mesmo_modelo() -> None:
    tentativas: List[str] = []
    esperas: List[float] = []

    class _Interactions:
        def create(self, **kwargs: Any) -> Any:
            tentativas.append(kwargs["model"])
            if len(tentativas) <= 2:
                raise _FakeServiceUnavailableError(kwargs["model"])
            return SimpleNamespace(output_text='{"ok": true}')

    client = SimpleNamespace(interactions=_Interactions())
    interacao, modelo = executar_interacao_com_resiliencia(
        client=client,
        modelo_principal="gemini-4-hydrogen",
        fallback_models=("gemini-3.5-flash-lite",),
        system_instruction="sys",
        input_text="in",
        response_format={"type": "text"},
        max_retries=2,
        base_delay_seconds=1.5,
        sleep_fn=esperas.append,
    )

    assert interacao.output_text == '{"ok": true}'
    assert modelo == "gemini-4-hydrogen"
    assert len(tentativas) == 3
    assert esperas == [1.5, 3.0]


def test_categorizer_faz_fallback_automatico_em_503_e_registra_modelo_efetivo(tmp_path: Path) -> None:
    chamadas: List[str] = []
    esperas: List[float] = []

    class _Interactions:
        def create(self, **kwargs: Any) -> Any:
            modelo = kwargs["model"]
            chamadas.append(modelo)
            if modelo == "gemini-4-hydrogen":
                raise _FakeServiceUnavailableError(modelo)
            payload = {
                "itens": [
                    {
                        "descricao_original": "ARR T1 5KG",
                        "nome_limpo": "Arroz Tipo 1 5kg",
                        "categoria_macro": "Alimentação",
                        "subcategoria": "Grãos Básicos",
                        "saude_financeira": 1,
                        "saude_biologica": 2,
                    }
                ]
            }
            return SimpleNamespace(
                output_text=json.dumps(payload),
                usage=SimpleNamespace(total_input_tokens=100, total_output_tokens=60, total_tokens=160),
            )

    db = DatabaseManager(tmp_path / "fallback_f1.db")
    categorizador = CategorizadorProdutos(
        db=db,
        api_key="fake-key",
        model="gemini-4-hydrogen",
        fallback_models=("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"),
        usar_mock=False,
        genai_client=SimpleNamespace(interactions=_Interactions()),
        max_retries=2,
        base_delay_seconds=1.5,
        sleep_fn=esperas.append,
    )

    nota = NotaExtraida(
        chave_acesso="43261200000000000000650010000005031000000503",
        estabelecimento="SUPERMERCADO TESTE 503",
        categoria_estabelecimento="Mercado",
        data_compra="2026-12-14",
        valor_total=28.90,
        origem="exemplo",
        itens=[
            ItemExtraido(
                descricao_bruta="ARR T1 5KG",
                quantidade=1,
                unidade="PCT",
                valor_unitario=28.90,
                valor_total=28.90,
            )
        ],
    )

    resultado = categorizador.processar_nota(nota)

    # 3 tentativas no modelo principal (1 + 2 retries com backoff 1.5s, 3.0s) + 1 chamada bem-sucedida no fallback
    assert chamadas == [
        "gemini-4-hydrogen",
        "gemini-4-hydrogen",
        "gemini-4-hydrogen",
        "gemini-3.5-flash-lite",
    ]
    assert esperas == [1.5, 3.0]
    assert resultado.modelo == "gemini-3.5-flash-lite"
    assert resultado.usou_fallback is True
    assert resultado.tokens_totais == 160

    metricas = db.obter_metricas_ia()
    assert len(metricas) == 1
    assert metricas[0]["modelo"] == "gemini-3.5-flash-lite"


def test_advisor_fase2_faz_fallback_automatico_em_429(tmp_path: Path) -> None:
    chamadas: List[str] = []

    class _Interactions:
        def create(self, **kwargs: Any) -> Any:
            modelo = kwargs["model"]
            chamadas.append(modelo)
            if modelo == "gemini-4-hydrogen":
                raise _FakeRateLimitError()
            payload = {
                "resumo_executivo": "Resumo equilibrado.",
                "saude_financeira": "Maioria em itens essenciais.",
                "saude_biologica": "Boa base nutricional.",
                "acoes_praticas": ["Manter lista fechada", "Evitar refrigerantes", "Comparar preços"],
                "alertas_destaque": [],
            }
            return SimpleNamespace(
                output_text=json.dumps(payload),
                usage=SimpleNamespace(total_input_tokens=150, total_output_tokens=90, total_tokens=240),
            )

    db = DatabaseManager(tmp_path / "fallback_f2.db")
    advisor = GeradorParecerAnalitico(
        db=db,
        api_key="fake-key",
        model="gemini-4-hydrogen",
        fallback_models=("gemini-3.5-flash-lite",),
        usar_mock=False,
        genai_client=SimpleNamespace(interactions=_Interactions()),
        max_retries=1,
        base_delay_seconds=1.5,
        sleep_fn=lambda _: None,
    )
    resumo = ResumoAgregadoIA(
        recorte="Mercado",
        periodo="2026-12-01 a 2026-12-14",
        total_gasto=200.0,
        total_notas=2,
        total_itens=10,
        media_saude_financeira=1.5,
        media_saude_biologica=1.6,
        itens_biologia_na=2,
    )

    parecer, meta = advisor.gerar_parecer(resumo)
    assert chamadas == ["gemini-4-hydrogen", "gemini-4-hydrogen", "gemini-3.5-flash-lite"]
    assert meta["modelo"] == "gemini-3.5-flash-lite"
    assert meta["usou_fallback"] is True
    assert parecer.resumo_executivo == "Resumo equilibrado."


def test_erro_amigavel_quando_todos_modelos_falham_com_503() -> None:
    class _Always503:
        def create(self, **kwargs: Any) -> Any:
            raise _FakeServiceUnavailableError(kwargs["model"])

    with pytest.raises(GeminiResilientError) as exc_info:
        executar_interacao_com_resiliencia(
            client=SimpleNamespace(interactions=_Always503()),
            modelo_principal="gemini-4-hydrogen",
            fallback_models=("gemini-3.5-flash-lite",),
            system_instruction="sys",
            input_text="in",
            response_format={"type": "text"},
            max_retries=1,
            base_delay_seconds=1.5,
            sleep_fn=lambda _: None,
        )

    msg = str(exc_info.value)
    assert "sobrecarregados" in msg or "503/429" in msg
    assert "Modo Demonstração" in msg
    # Não deve despejar o dicionário técnico cru na mensagem do usuário
    assert "{'error':" not in msg


def test_erro_autenticacao_falha_rapido_sem_retries() -> None:
    chamadas: List[str] = []

    class _Always401:
        def create(self, **kwargs: Any) -> Any:
            chamadas.append(kwargs["model"])
            raise _FakeAuthError()

    with pytest.raises(GeminiResilientError) as exc_info:
        executar_interacao_com_resiliencia(
            client=SimpleNamespace(interactions=_Always401()),
            modelo_principal="gemini-4-hydrogen",
            fallback_models=("gemini-3.5-flash-lite",),
            system_instruction="sys",
            input_text="in",
            response_format={"type": "text"},
            max_retries=2,
            base_delay_seconds=1.5,
            sleep_fn=lambda _: None,
        )

    assert len(chamadas) == 1
    assert "GEMINI_API_KEY" in str(exc_info.value)


def test_pareamento_tolerante_por_item_id_com_variacoes_e_markdown_json(tmp_path: Path) -> None:
    """Mesmo se a LLM alterar acento/caixa/espaços ou envolver o JSON em ```json, pareia via item_id."""
    desc_estranha = "  MACARRÃO\tINSTANT.\nCOREANO   " + ("X" * 160)
    prompt_capturado: List[str] = []

    class _Interactions:
        def create(self, **kwargs: Any) -> Any:
            prompt_capturado.append(kwargs["input"])
            payload = {
                "itens": [
                    {
                        "item_id": 1,
                        "descricao_original": "macarrao instant coreano modificado pela ia",
                        "nome_limpo": "Macarrão Instantâneo Coreano",
                        "categoria_macro": "alimentacao",  # sem acento e minúsculo -> normalizado!
                        "subcategoria": "Ultraprocessados",
                        "saude_financeira": "3",  # string numérica -> int 3!
                        "saude_biologica": "3",
                    }
                ]
            }
            return SimpleNamespace(
                output_text=f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```",
                usage=SimpleNamespace(total_input_tokens=80, total_output_tokens=50, total_tokens=130),
            )

    db = DatabaseManager(tmp_path / "pareamento_id.db")
    cat = CategorizadorProdutos(
        db=db,
        api_key="AIzaSyTesteFakeKey1234567890ABCDEF",
        model="gemini-4-hydrogen",
        usar_mock=False,
        genai_client=SimpleNamespace(interactions=_Interactions()),
    )
    nota = NotaExtraida(
        chave_acesso="43261200000000000000650010000008881000000888",
        estabelecimento="SUPERMERCADO REAL RS",
        categoria_estabelecimento="Mercado",
        data_compra="2026-12-14",
        valor_total=14.90,
        origem="qr_code",
        itens=[
            ItemExtraido(
                descricao_bruta=desc_estranha,
                quantidade=1,
                unidade="UN",
                valor_unitario=14.90,
                valor_total=14.90,
            )
        ],
    )

    res = cat.processar_nota(nota)
    assert not res.duplicada
    itens_salvos = db.listar_itens_detalhados()
    assert len(itens_salvos) == 1
    assert itens_salvos[0]["nome_limpo"] == "Macarrão Instantâneo Coreano"
    assert itens_salvos[0]["categoria_macro"] == "Alimentação"
    assert itens_salvos[0]["saude_financeira"] == 3
    assert itens_salvos[0]["saude_biologica"] == 3
    # Descrição longa foi higienizada/truncada antes de enviar para a LLM
    assert len(higienizar_descricao_para_llm(desc_estranha)) <= 120
    assert "\t" not in prompt_capturado[0]


def test_sanitizar_texto_erro_nunca_vaza_api_key() -> None:
    segredo = "AIzaSySecretKeyParaTeste9876543210XYZ"
    bruto = f"Erro 500 chamando https://api.example.com?key={segredo} com header x-goog-api-key: {segredo}"
    sanitizado = sanitizar_texto_erro(bruto, api_key=segredo)
    assert segredo not in sanitizado
    assert "[REDACTED" in sanitizado
    assert extrair_json_resposta('```json\n{"a": 1}\n```') == '{"a": 1}'


def test_cliente_gemini_tem_timeout_rigido_ms_e_sem_retries_ocultos() -> None:
    client = criar_cliente_gemini("AIzaSyFakeKeyParaTesteTimeout1234567890", timeout_ms=18_000)
    assert client.interactions.sdk_configuration.timeout_ms == 18_000
    assert client.interactions.sdk_configuration.retry_config.max_retries == 0


def test_retry_enxuto_limita_a_dois_modelos_e_um_retry() -> None:
    chamadas: List[str] = []

    class _Always503:
        def create(self, **kwargs: Any) -> Any:
            chamadas.append(kwargs["model"])
            raise _FakeServiceUnavailableError(kwargs["model"])

    with pytest.raises(GeminiResilientError):
        executar_interacao_com_resiliencia(
            client=SimpleNamespace(interactions=_Always503()),
            modelo_principal="gemini-4-hydrogen",
            fallback_models=("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-4-neon"),
            system_instruction="sys",
            input_text="in",
            response_format={"type": "text"},
            sleep_fn=lambda _: None,
        )

    # Máximo 2 modelos x (1 tentativa inicial + 1 retry) = 4 chamadas no total
    assert chamadas == [
        "gemini-4-hydrogen",
        "gemini-4-hydrogen",
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash-lite",
    ]
