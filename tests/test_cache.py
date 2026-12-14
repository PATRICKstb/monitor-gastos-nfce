"""Testes do cache de produtos (`cache_produtos`), batching em única chamada e economia de tokens."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

from src.ai.categorizer import CategorizadorProdutos
from src.database.db import DatabaseManager, normalizar_descricao
from src.models.schemas import ItemExtraido, NotaExtraida


class _FakeInteractions:
    """Spy para verificar quantas vezes a API do Gemini é invocada (batching + cache)."""

    def __init__(self) -> None:
        self.calls: List[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        payload = {
            "itens": [
                {
                    "descricao_original": "ARR T1 5KG",
                    "nome_limpo": "Arroz Tipo 1 5kg",
                    "categoria_macro": "Alimentação",
                    "subcategoria": "Grãos Básicos",
                    "saude_financeira": 1,
                    "saude_biologica": 2,
                },
                {
                    "descricao_original": "CABO USB-C 2M",
                    "nome_limpo": "Cabo USB-C 2m",
                    "categoria_macro": "Eletrônicos",
                    "subcategoria": "Acessórios Tech",
                    "saude_financeira": 2,
                    "saude_biologica": None,
                },
            ]
        }
        return SimpleNamespace(
            output_text=json.dumps(payload),
            usage=SimpleNamespace(
                total_input_tokens=180,
                total_output_tokens=110,
                total_tokens=290,
            ),
        )


class _FakeGenAIClient:
    def __init__(self) -> None:
        self.interactions = _FakeInteractions()


def test_normalizar_descricao() -> None:
    assert normalizar_descricao("  Maçã   Gala KG! ") == "maca gala kg"
    assert normalizar_descricao("ARR T1 5KG") == normalizar_descricao("  arr   t1   5kg ")


def test_cache_hits_evitam_nova_chamada_llm_e_contabilizam_economia(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "cache_test.db")
    fake_client = _FakeGenAIClient()

    categorizador = CategorizadorProdutos(
        db=db,
        api_key="chave-teste-falsa",
        model="gemini-4-hydrogen",
        usar_mock=False,
        genai_client=fake_client,
    )

    nota1 = NotaExtraida(
        chave_acesso="43261100000000000000650010000000011000000001",
        estabelecimento="SUPERMERCADO TESTE",
        categoria_estabelecimento="Mercado",
        data_compra="2026-12-01",
        valor_total=78.80,
        origem="exemplo",
        itens=[
            ItemExtraido(descricao_bruta="ARR T1 5KG", quantidade=1, unidade="PCT", valor_unitario=28.90, valor_total=28.90),
            ItemExtraido(descricao_bruta="CABO USB-C 2M", quantidade=1, unidade="UN", valor_unitario=49.90, valor_total=49.90),
        ],
    )

    res1 = categorizador.processar_nota(nota1)
    assert not res1.duplicada
    assert res1.cache_hits == 0
    assert res1.itens_enviados_llm == 2
    assert res1.tokens_totais == 290
    # Batching: 2 itens inéditos enviados em APENAS 1 chamada à API
    assert len(fake_client.interactions.calls) == 1

    # Segunda nota repete os mesmos itens (com variações de espaços e maiúsculas/minúsculas)
    nota2 = NotaExtraida(
        chave_acesso="43261200000000000000650010000000021000000002",
        estabelecimento="SUPERMERCADO TESTE 2",
        categoria_estabelecimento="Mercado",
        data_compra="2026-12-05",
        valor_total=76.80,
        origem="exemplo",
        itens=[
            ItemExtraido(descricao_bruta="  arr   t1 5kg ", quantidade=1, unidade="PCT", valor_unitario=27.90, valor_total=27.90),
            ItemExtraido(descricao_bruta="cabo usb-c 2m", quantidade=1, unidade="UN", valor_unitario=48.90, valor_total=48.90),
        ],
    )

    res2 = categorizador.processar_nota(nota2)
    assert not res2.duplicada
    assert res2.cache_hits == 2
    assert res2.itens_enviados_llm == 0
    assert res2.tokens_totais == 0
    assert res2.tokens_economizados_estimados > 0
    # Nenhuma chamada adicional à API foi feita!
    assert len(fake_client.interactions.calls) == 1

    cache = db.listar_cache_produtos()
    hits_por_chave = {c["descricao_normalizada"]: c["hit_count"] for c in cache}
    assert hits_por_chave["arr t1 5kg"] == 1
    assert hits_por_chave["cabo usb-c 2m"] == 1


def test_prevencao_de_nota_duplicada_por_chave_acesso(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "dup_test.db")
    categorizador = CategorizadorProdutos(db=db, usar_mock=True)

    nota = NotaExtraida(
        chave_acesso="43261200000000000000650010000000991000000099",
        estabelecimento="MERCADO CENTRAL",
        categoria_estabelecimento="Mercado",
        data_compra="2026-12-08",
        valor_total=12.00,
        origem="exemplo",
        itens=[
            ItemExtraido(descricao_bruta="BANANA PRATA KG", quantidade=1, unidade="KG", valor_unitario=12.00, valor_total=12.00),
        ],
    )

    primeira = categorizador.processar_nota(nota)
    segunda = categorizador.processar_nota(nota)

    assert not primeira.duplicada
    assert segunda.duplicada
    assert len(db.listar_notas()) == 1
