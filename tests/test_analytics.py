"""Testes da camada determinística (totais, médias ponderadas, exclusão de NULL e anomalias)."""

from __future__ import annotations

from src.analytics.metrics import (
    aplicar_filtros_cruzados,
    calcular_metricas_dashboard,
    converter_media_para_score,
    extrair_filtros_selecao_plotly,
    filtrar_itens,
    montar_resumo_agregado,
)


def _item(
    *,
    item_id: int,
    nota_id: int = 1,
    data: str = "2026-12-01",
    estab_cat: str = "Mercado",
    nome: str,
    desc_norm: str,
    cat: str,
    subcat: str,
    vunit: float,
    vtotal: float,
    fin: int,
    bio: int | None,
) -> dict:
    return {
        "id": item_id,
        "nota_id": nota_id,
        "data_compra": data,
        "categoria_estabelecimento": estab_cat,
        "nome_limpo": nome,
        "descricao_normalizada": desc_norm,
        "categoria_macro": cat,
        "subcategoria": subcat,
        "valor_unitario": vunit,
        "valor_total": vtotal,
        "saude_financeira": fin,
        "saude_biologica": bio,
    }


def test_media_biologica_ignora_estritamente_itens_null() -> None:
    """Itens N/A (como cabo USB e lâmpada) NUNCA podem distorcer a média biológica."""
    alimentos = [
        _item(
            item_id=1,
            nome="Brócolis",
            desc_norm="brocolis",
            cat="Alimentação",
            subcat="Hortifrúti",
            vunit=10.0,
            vtotal=10.0,
            fin=1,
            bio=1,
        ),
        _item(
            item_id=2,
            nome="Refrigerante 2L",
            desc_norm="refrigerante 2l",
            cat="Alimentação",
            subcat="Ultraprocessados",
            vunit=10.0,
            vtotal=30.0,
            fin=3,
            bio=3,
        ),
    ]
    # Média biológica esperada apenas nos alimentos: (1*10 + 3*30) / (10 + 30) = 100 / 40 = 2.50
    metricas_so_alimentos = calcular_metricas_dashboard(alimentos)
    assert metricas_so_alimentos["media_saude_biologica"] == 2.50
    assert metricas_so_alimentos["itens_biologia_na"] == 0

    # Adiciona itens caros não biológicos (R$ 150,00 com saude_biologica=None)
    com_nao_biologicos = alimentos + [
        _item(
            item_id=3,
            estab_cat="Casa & Eletrônicos",
            nome="Cabo USB-C 2m",
            desc_norm="cabo usb c 2m",
            cat="Eletrônicos",
            subcat="Acessórios Tech",
            vunit=100.0,
            vtotal=100.0,
            fin=2,
            bio=None,
        ),
        _item(
            item_id=4,
            estab_cat="Casa & Eletrônicos",
            nome="Lâmpada LED 9W",
            desc_norm="lampada led 9w",
            cat="Casa",
            subcat="Iluminação/Elétrica",
            vunit=50.0,
            vtotal=50.0,
            fin=1,
            bio=None,
        ),
    ]

    metricas_geral = calcular_metricas_dashboard(com_nao_biologicos)
    # A média biológica DEVE permanecer exatamente 2.50!
    assert metricas_geral["media_saude_biologica"] == 2.50
    assert metricas_geral["itens_biologia_aplicaveis"] == 2
    assert metricas_geral["itens_biologia_na"] == 2

    # Enquanto a média financeira ponderada inclui todos os R$ 190,00:
    # (1*10 + 3*30 + 2*100 + 1*50) / 190 = (10 + 90 + 200 + 50) / 190 = 350 / 190 = 1.84
    assert metricas_geral["media_saude_financeira"] == 1.84
    assert metricas_geral["total_gasto"] == 190.0


def test_quando_todos_itens_sao_na_biologico_retorna_none() -> None:
    itens = [
        _item(
            item_id=1,
            estab_cat="Casa & Eletrônicos",
            nome="Lâmpada LED",
            desc_norm="lampada led",
            cat="Casa",
            subcat="Iluminação/Elétrica",
            vunit=15.0,
            vtotal=15.0,
            fin=1,
            bio=None,
        )
    ]
    metricas = calcular_metricas_dashboard(itens)
    assert metricas["media_saude_biologica"] is None
    assert metricas["score_biologico_100"] is None
    assert metricas["itens_biologia_na"] == 1


def test_deteccao_de_anomalias_e_resumo_agregado() -> None:
    itens = [
        _item(
            item_id=1,
            nota_id=1,
            data="2026-11-10",
            nome="Banana Prata",
            desc_norm="banana prata kg",
            cat="Alimentação",
            subcat="Hortifrúti",
            vunit=6.00,
            vtotal=6.00,
            fin=1,
            bio=1,
        ),
        _item(
            item_id=2,
            nota_id=2,
            data="2026-12-01",
            nome="Banana Prata",
            desc_norm="banana prata kg",
            cat="Alimentação",
            subcat="Hortifrúti",
            vunit=9.00,  # +50% acima da média anterior -> dispara alerta!
            vtotal=9.00,
            fin=1,
            bio=1,
        ),
        _item(
            item_id=3,
            nota_id=2,
            data="2026-12-01",
            estab_cat="Lazer",
            nome="Combo Pizza Delivery",
            desc_norm="combo pizza delivery",
            cat="Lazer",
            subcat="Delivery/Prontos",
            vunit=85.00,
            vtotal=85.00,
            fin=3,
            bio=3,
        ),
    ]

    metricas = calcular_metricas_dashboard(itens, recorte_label="Geral")
    tipos_alertas = {a.tipo for a in metricas["alertas"]}
    assert "excesso_superfluos" in tipos_alertas
    assert "excesso_delivery" in tipos_alertas
    assert "alta_preco_item" in tipos_alertas

    resumo = montar_resumo_agregado(metricas)
    json_str = resumo.model_dump_json()
    assert "Combo Pizza Delivery" in json_str
    assert resumo.total_gasto == 100.0


def test_filtro_mercado_vs_geral_e_score() -> None:
    itens = [
        _item(
            item_id=1,
            estab_cat="Mercado",
            nome="Arroz",
            desc_norm="arroz",
            cat="Alimentação",
            subcat="Grãos Básicos",
            vunit=25.0,
            vtotal=25.0,
            fin=1,
            bio=2,
        ),
        _item(
            item_id=2,
            estab_cat="Casa & Eletrônicos",
            nome="Cabo USB",
            desc_norm="cabo usb",
            cat="Eletrônicos",
            subcat="Acessórios Tech",
            vunit=50.0,
            vtotal=50.0,
            fin=2,
            bio=None,
        ),
    ]
    assert len(filtrar_itens(itens, recorte="mercado")) == 1
    assert len(filtrar_itens(itens, recorte="geral")) == 2
    assert converter_media_para_score(1.0) == 100.0
    assert converter_media_para_score(2.0) == 50.0
    assert converter_media_para_score(3.0) == 0.0


def test_cross_filtering_extracao_e_aplicacao_combinada() -> None:
    estado_fin = {"selection": {"points": [{"y": "3 - Supérfluo", "customdata": [3]}]}}
    estado_subcat = {"selection": {"points": [{"y": "Ultraprocessados"}]}}
    estado_tempo = {"selection": {"points": [{"x": "2026-12-03"}]}}

    filtros = extrair_filtros_selecao_plotly(
        estado_fin=estado_fin,
        estado_subcat=estado_subcat,
        estado_tempo=estado_tempo,
    )
    assert filtros["saude_financeira"] == [3]
    assert filtros["subcategoria"] == ["Ultraprocessados"]
    assert filtros["data_compra"] == ["2026-12-03"]
    assert filtros["saude_biologica"] == []

    itens = [
        _item(
            item_id=1,
            data="2026-12-03",
            nome="Refrigerante 2L",
            desc_norm="refrigerante 2l",
            cat="Alimentação",
            subcat="Ultraprocessados",
            vunit=11.0,
            vtotal=33.0,
            fin=3,
            bio=3,
        ),
        _item(
            item_id=2,
            data="2026-12-03",
            nome="Banana Prata",
            desc_norm="banana prata",
            cat="Alimentação",
            subcat="Hortifrúti",
            vunit=8.0,
            vtotal=8.0,
            fin=1,
            bio=1,
        ),
        _item(
            item_id=3,
            data="2026-11-18",
            nome="Biscoito Recheado",
            desc_norm="biscoito recheado",
            cat="Alimentação",
            subcat="Ultraprocessados",
            vunit=5.0,
            vtotal=10.0,
            fin=3,
            bio=3,
        ),
    ]

    # Todos os filtros de clique combinados -> apenas item 1
    filtrados_todos = aplicar_filtros_cruzados(itens, filtros)
    assert [i["id"] for i in filtrados_todos] == [1]

    # Excluindo o eixo 'data_compra' (para o próprio gráfico temporal manter todas as datas compatíveis) -> itens 1 e 3
    filtrados_sem_data = aplicar_filtros_cruzados(itens, filtros, excluir_eixo="data_compra")
    assert [i["id"] for i in filtrados_sem_data] == [1, 3]
