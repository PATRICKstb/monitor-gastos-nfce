"""Testes unitários dos schemas Pydantic (validação estrita e saude_biologica=None)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from src.models.schemas import (
    ItemCategorizado,
    LoteCategorizacaoResponse,
    ParecerAnaliticoIA,
    ResumoAgregadoIA,
)


def test_item_categorizado_aceita_saude_biologica_null() -> None:
    item = ItemCategorizado(
        descricao_original="CABO USB-C TURBO 2M",
        nome_limpo="Cabo USB-C Turbo 2m",
        categoria_macro="Eletrônicos",
        subcategoria="Acessórios Tech",
        saude_financeira=2,
        saude_biologica=None,
    )
    assert item.saude_biologica is None
    assert item.saude_financeira == 2


def test_item_categorizado_normaliza_string_na_para_none() -> None:
    item = ItemCategorizado(
        descricao_original="LAMPADA LED 9W",
        nome_limpo="Lâmpada LED 9W",
        categoria_macro="Casa",
        subcategoria="Iluminação/Elétrica",
        saude_financeira=1,
        saude_biologica="N/A",  # type: ignore[arg-type]
    )
    assert item.saude_biologica is None


@pytest.mark.parametrize("nota_invalida", [0, 4, -1])
def test_rejeita_saude_financeira_fora_da_escala(nota_invalida: int) -> None:
    with pytest.raises(ValidationError):
        ItemCategorizado(
            descricao_original="ARR T1 5KG",
            nome_limpo="Arroz Tipo 1 5kg",
            categoria_macro="Alimentação",
            subcategoria="Grãos Básicos",
            saude_financeira=nota_invalida,  # type: ignore[arg-type]
            saude_biologica=2,
        )


def test_rejeita_categoria_macro_invalida() -> None:
    with pytest.raises(ValidationError):
        ItemCategorizado(
            descricao_original="ITEM X",
            nome_limpo="Item X",
            categoria_macro="Categoria Inexistente",  # type: ignore[arg-type]
            subcategoria="Outros",
            saude_financeira=1,
            saude_biologica=None,
        )


def test_lote_categorizacao_json_roundtrip() -> None:
    json_payload = """
    {
      "itens": [
        {
          "descricao_original": "ARR T1 5KG",
          "nome_limpo": "Arroz Tipo 1 5kg",
          "categoria_macro": "Alimentação",
          "subcategoria": "Grãos Básicos",
          "saude_financeira": 1,
          "saude_biologica": 2
        },
        {
          "descricao_original": "CABO USB 2M",
          "nome_limpo": "Cabo USB 2m",
          "categoria_macro": "Eletrônicos",
          "subcategoria": "Acessórios Tech",
          "saude_financeira": 2,
          "saude_biologica": null
        }
      ]
    }
    """
    lote = LoteCategorizacaoResponse.model_validate_json(json_payload)
    assert len(lote.itens) == 2
    assert lote.itens[0].saude_biologica == 2
    assert lote.itens[1].saude_biologica is None

    schema = LoteCategorizacaoResponse.model_json_schema()
    assert "properties" in schema and "itens" in schema["properties"]


def test_resumo_agregado_e_parecer_validos() -> None:
    resumo = ResumoAgregadoIA(
        recorte="Mercado",
        periodo="2026-11-18 a 2026-12-03",
        total_gasto=350.0,
        total_notas=2,
        total_itens=15,
        media_saude_financeira=1.5,
        media_saude_biologica=1.8,
        itens_biologia_na=3,
    )
    parecer = ParecerAnaliticoIA(
        resumo_executivo="Compras equilibradas com oportunidade de redução em ultraprocessados.",
        saude_financeira="Boa proporção de essenciais.",
        saude_biologica="Itens in natura lideram o recorte nutricional.",
        acoes_praticas=["Manter lista fechada", "Limitar refrigerantes", "Comparar preços no atacarejo"],
    )
    assert resumo.itens_biologia_na == 3
    assert len(parecer.acoes_praticas) == 3
