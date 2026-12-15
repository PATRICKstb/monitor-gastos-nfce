"""Camada 100% determinística (Python/SQL, custo zero de tokens) para cálculos, anomalias e agregação."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from src.models.schemas import AlertaAnomalia, DestaquePositivo, ItemOfensor, ResumoAgregadoIA

OPCOES_PERIODO = (
    "Todo o período",
    "Últimos 7 dias",
    "Últimos 30 dias",
    "Este mês",
    "Personalizado",
)

ROTULOS_FINANCEIRO = {
    1: "1 - Essencial",
    2: "2 - Questionável",
    3: "3 - Supérfluo",
}

ROTULOS_BIOLOGICO = {
    1: "1 - Benéfico",
    2: "2 - Neutro",
    3: "3 - Prejudicial",
}


def filtrar_itens(
    itens: Sequence[Dict[str, Any]],
    *,
    recorte: str = "mercado",
    categorias: Optional[Sequence[str]] = None,
    data_inicio: Optional[str] = None,
    data_fim: Optional[str] = None,
    saude_financeira_niveis: Optional[Sequence[int]] = None,
    saude_biologica_niveis: Optional[Sequence[int]] = None,
    subcategorias: Optional[Sequence[str]] = None,
    datas_especificas: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """Filtra itens por recorte ('mercado' vs 'geral'), sidebar e filtros cruzados dos gráficos."""
    resultado: List[Dict[str, Any]] = []
    categorias_set = set(categorias) if categorias is not None else None
    fin_set = {int(n) for n in saude_financeira_niveis} if saude_financeira_niveis else None
    bio_set = {int(n) for n in saude_biologica_niveis} if saude_biologica_niveis else None
    subcats_set = set(subcategorias) if subcategorias else None
    datas_set = set(datas_especificas) if datas_especificas else None

    for item in itens:
        if recorte == "mercado":
            eh_mercado = (
                item.get("categoria_estabelecimento") == "Mercado"
                or item.get("categoria_macro") in ("Alimentação", "Higiene & Limpeza")
            )
            if not eh_mercado:
                continue

        if categorias_set is not None and item.get("categoria_macro") not in categorias_set:
            continue

        data_item = str(item.get("data_compra") or "")
        if data_inicio and data_item < data_inicio:
            continue
        if data_fim and data_item > data_fim:
            continue

        if fin_set is not None and int(item.get("saude_financeira") or 0) not in fin_set:
            continue

        if bio_set is not None:
            bio_val = item.get("saude_biologica")
            if bio_val is None or int(bio_val) not in bio_set:
                continue

        if subcats_set is not None and item.get("subcategoria") not in subcats_set:
            continue

        if datas_set is not None and data_item not in datas_set:
            continue

        resultado.append(item)

    return resultado


SLOTS_CROSS_FILTER = ("fin", "bio", "cat", "subcat", "data")


def resolver_intervalo_periodo(
    opcao: str,
    *,
    referencia: Optional[date] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Converte uma opção rápida de período em `(data_inicio_iso, data_fim_iso)`."""
    ref = referencia or date.today()
    if opcao == "Últimos 7 dias":
        return (ref - timedelta(days=7)).isoformat(), ref.isoformat()
    if opcao == "Últimos 30 dias":
        return (ref - timedelta(days=30)).isoformat(), ref.isoformat()
    if opcao == "Este mês":
        return ref.replace(day=1).isoformat(), ref.isoformat()
    return None, None


def criar_cross_filters_vazios() -> Dict[str, Any]:
    """Retorna o estado inicial limpo dos filtros cruzados por slot."""
    return {slot: None for slot in SLOTS_CROSS_FILTER}


def _normalizar_para_lista(valor: Any) -> Optional[List[Any]]:
    if valor is None:
        return None
    if isinstance(valor, (list, tuple, set)):
        lista = [v for v in valor if v is not None]
        return lista or None
    return [valor]


def aplicar_cross_filters(
    itens: Sequence[Dict[str, Any]],
    cross_filters: Dict[str, Any],
    *,
    excluir_slot: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Aplica seleções múltiplas entre gráficos (lógica E / AND), podendo excluir um slot.

    Quando `excluir_slot` é informado, aplica todos os filtros ativos dos OUTROS gráficos,
    mantendo o próprio gráfico com suas demais barras visíveis e consistentes.
    """
    fin = None if excluir_slot == "fin" else _normalizar_para_lista(cross_filters.get("fin"))
    bio = None if excluir_slot == "bio" else _normalizar_para_lista(cross_filters.get("bio"))
    cats = None if excluir_slot == "cat" else _normalizar_para_lista(cross_filters.get("cat"))
    subcats = None if excluir_slot == "subcat" else _normalizar_para_lista(cross_filters.get("subcat"))
    datas = None if excluir_slot == "data" else _normalizar_para_lista(cross_filters.get("data"))

    return filtrar_itens(
        itens,
        recorte="geral",
        categorias=cats,
        saude_financeira_niveis=fin,
        saude_biologica_niveis=bio,
        subcategorias=subcats,
        datas_especificas=datas,
    )


def extrair_pontos_plotly(estado_widget: Any) -> List[Dict[str, Any]]:
    """Extrai de forma segura a lista `selection.points` retornada por `st.plotly_chart`."""
    if not estado_widget:
        return []
    selection = estado_widget.get("selection") if isinstance(estado_widget, dict) else getattr(estado_widget, "selection", None)
    if not selection:
        return []
    points = selection.get("points") if isinstance(selection, dict) else getattr(selection, "points", None)
    if not points:
        return []
    return [dict(p) if isinstance(p, dict) else {} for p in points]


def extrair_valor_slot_plotly(slot: str, estado_widget: Any) -> Any:
    """Extrai o valor selecionado para um único slot a partir de `selection['points']`.

    Retorna `None` quando `points` vier vazio (desseleção direta no gráfico).
    """
    pontos = extrair_pontos_plotly(estado_widget)
    if not pontos:
        return None

    if slot in ("fin", "bio"):
        mapa = {v: k for k, v in (ROTULOS_FINANCEIRO if slot == "fin" else ROTULOS_BIOLOGICO).items()}
        niveis: List[int] = []
        for p in pontos:
            custom = p.get("customdata")
            nivel: Optional[int] = None
            if isinstance(custom, (list, tuple)) and custom:
                try:
                    nivel = int(custom[0])
                except (TypeError, ValueError):
                    nivel = None
            elif isinstance(custom, (int, float)):
                nivel = int(custom)
            if nivel is None:
                nivel = mapa.get(str(p.get("y") or ""))
            if nivel in (1, 2, 3) and nivel not in niveis:
                niveis.append(nivel)
        if not niveis:
            return None
        return niveis[0] if len(niveis) == 1 else sorted(niveis)

    campo = "x" if slot == "data" else "y"
    valores: List[str] = []
    for p in pontos:
        val = p.get(campo)
        if val is not None:
            texto = str(val).strip()
            if texto and texto not in valores:
                valores.append(texto)
    if not valores:
        return None
    return valores[0] if len(valores) == 1 else valores


def calcular_media_ponderada(valores_e_pesos: Iterable[Tuple[float, float]]) -> Optional[float]:
    """Calcula a média ponderada ignorando entradas com peso nulo ou negativo."""
    soma_ponderada = 0.0
    soma_pesos = 0.0
    for valor, peso in valores_e_pesos:
        if peso > 0:
            soma_ponderada += float(valor) * float(peso)
            soma_pesos += float(peso)
    if soma_pesos <= 0:
        return None
    return round(soma_ponderada / soma_pesos, 2)


def converter_media_para_score(media: Optional[float]) -> Optional[float]:
    """Converte a média na escala 1..3 (menor = melhor) para um Score intuitivo 0..100 (maior = melhor)."""
    if media is None:
        return None
    score = ((3.0 - float(media)) / 2.0) * 100.0
    return round(max(0.0, min(100.0, score)), 1)


def _detectar_anomalias_preco_historico(itens: Sequence[Dict[str, Any]]) -> List[AlertaAnomalia]:
    """Identifica itens cujo preço unitário mais recente ficou >= 25% acima da média histórica anterior."""
    historico_por_item: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for item in itens:
        chave = item.get("descricao_normalizada") or item.get("nome_limpo", "")
        if chave and float(item.get("valor_unitario") or 0) > 0:
            historico_por_item[chave].append(item)

    alertas: List[AlertaAnomalia] = []
    for _, ocorrencias in historico_por_item.items():
        if len(ocorrencias) < 2:
            continue
        ordenadas = sorted(ocorrencias, key=lambda x: (x.get("data_compra", ""), x.get("id", 0)))
        anteriores = ordenadas[:-1]
        mais_recente = ordenadas[-1]

        media_anterior = sum(float(x["valor_unitario"]) for x in anteriores) / len(anteriores)
        preco_atual = float(mais_recente["valor_unitario"])
        if media_anterior <= 0:
            continue

        variacao_pct = ((preco_atual - media_anterior) / media_anterior) * 100.0
        if variacao_pct >= 25.0:
            alertas.append(
                AlertaAnomalia(
                    tipo="alta_preco_item",
                    severidade="atencao",
                    titulo=f"Alta de preço detectada: {mais_recente['nome_limpo']}",
                    descricao=(
                        f"Preço unitário saltou para R$ {preco_atual:.2f} em {mais_recente['data_compra']} "
                        f"(+{variacao_pct:.1f}% frente à média anterior de R$ {media_anterior:.2f})."
                    ),
                    valor_envolvido=round(float(mais_recente["valor_total"]), 2),
                )
            )
    return alertas


def calcular_economia_cache(
    metricas_ia: Sequence[Dict[str, Any]],
    cache_produtos: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """Consolida as métricas reais de economia de tokens proporcionadas pela tabela `cache_produtos`."""
    fase1 = [m for m in metricas_ia if m.get("fase") == "categorizacao_lote"]
    fase2 = [m for m in metricas_ia if m.get("fase") == "feedback_analitico"]

    total_itens_processados = sum(int(m.get("itens_total") or 0) for m in fase1)
    total_cache_hits = sum(int(m.get("cache_hits") or 0) for m in fase1)
    total_enviados_llm = sum(int(m.get("itens_enviados_llm") or 0) for m in fase1)
    tokens_economizados = sum(int(m.get("tokens_economizados_estimados") or 0) for m in fase1)

    tokens_reais_fase1 = sum(int(m.get("tokens_totais") or 0) for m in fase1)
    tokens_reais_fase2 = sum(int(m.get("tokens_totais") or 0) for m in fase2)
    tokens_reais_totais = tokens_reais_fase1 + tokens_reais_fase2

    taxa_hit_pct = (
        round((total_cache_hits / total_itens_processados) * 100.0, 1)
        if total_itens_processados > 0
        else 0.0
    )

    chamadas_api_fase1 = sum(1 for m in fase1 if int(m.get("itens_enviados_llm") or 0) > 0)
    chamadas_evitadas_por_batch_e_cache = max(0, total_itens_processados - chamadas_api_fase1)

    return {
        "total_itens_processados": total_itens_processados,
        "total_cache_hits": total_cache_hits,
        "total_enviados_llm": total_enviados_llm,
        "taxa_cache_hit_pct": taxa_hit_pct,
        "chamadas_api_fase1": chamadas_api_fase1,
        "chamadas_api_fase2": len(fase2),
        "chamadas_evitadas_total": chamadas_evitadas_por_batch_e_cache,
        "tokens_reais_fase1": tokens_reais_fase1,
        "tokens_reais_fase2": tokens_reais_fase2,
        "tokens_reais_totais": tokens_reais_totais,
        "tokens_economizados_estimados": tokens_economizados,
        "produtos_em_cache": len(cache_produtos),
    }


def calcular_metricas_dashboard(
    itens: Sequence[Dict[str, Any]],
    *,
    metricas_ia: Sequence[Dict[str, Any]] = (),
    cache_produtos: Sequence[Dict[str, Any]] = (),
    recorte_label: str = "Mercado (Financeiro + Nutricional)",
) -> Dict[str, Any]:
    """Executa todos os cálculos determinísticos (totais, médias ponderadas, séries e anomalias)."""
    economia_cache = calcular_economia_cache(metricas_ia, cache_produtos)

    if not itens:
        return {
            "recorte_label": recorte_label,
            "periodo": "Sem dados",
            "total_gasto": 0.0,
            "total_notas": 0,
            "total_itens": 0,
            "ticket_medio": 0.0,
            "media_saude_financeira": 0.0,
            "score_financeiro_100": 0.0,
            "media_saude_biologica": None,
            "score_biologico_100": None,
            "itens_biologia_aplicaveis": 0,
            "itens_biologia_na": 0,
            "gastos_por_categoria": {},
            "percentual_por_categoria": {},
            "gastos_por_subcategoria": {},
            "distribuicao_financeira_valor": {v: 0.0 for v in ROTULOS_FINANCEIRO.values()},
            "distribuicao_financeira_pct": {v: 0.0 for v in ROTULOS_FINANCEIRO.values()},
            "distribuicao_biologica_valor": {v: 0.0 for v in ROTULOS_BIOLOGICO.values()},
            "distribuicao_biologica_pct": {v: 0.0 for v in ROTULOS_BIOLOGICO.values()},
            "evolucao_temporal": [],
            "alertas": [],
            "destaques_positivos": [],
            "top_ofensores_financeiros": [],
            "top_ofensores_biologicos": [],
            "top_acertos_financeiros": [],
            "top_acertos_biologicos": [],
            "economia_cache": economia_cache,
        }

    total_gasto = round(sum(float(i["valor_total"]) for i in itens), 2)
    notas_ids = {i["nota_id"] for i in itens}
    total_notas = len(notas_ids)
    total_itens = len(itens)
    ticket_medio = round(total_gasto / total_notas, 2) if total_notas > 0 else 0.0

    datas = sorted({str(i.get("data_compra", "")) for i in itens if i.get("data_compra")})
    periodo = f"{datas[0]} a {datas[-1]}" if len(datas) > 1 else (datas[0] if datas else "Sem período")

    # 1. Média ponderada da Saúde Financeira (todos os itens)
    media_fin = calcular_media_ponderada(
        (float(i["saude_financeira"]), float(i["valor_total"])) for i in itens
    ) or 0.0

    # 2. Média ponderada da Saúde Biológica (IGNORA ESTRITAMENTE valores NULL / None)
    itens_bio = [i for i in itens if i.get("saude_biologica") is not None]
    itens_bio_na = total_itens - len(itens_bio)
    media_bio = calcular_media_ponderada(
        (float(i["saude_biologica"]), float(i["valor_total"])) for i in itens_bio
    )

    # 3. Totais por categoria macro e subcategoria
    por_categoria: Dict[str, float] = defaultdict(float)
    por_subcategoria: Dict[str, float] = defaultdict(float)
    dist_fin_val = {1: 0.0, 2: 0.0, 3: 0.0}
    dist_bio_val = {1: 0.0, 2: 0.0, 3: 0.0}

    for item in itens:
        val = float(item["valor_total"])
        por_categoria[item["categoria_macro"]] += val
        por_subcategoria[item["subcategoria"]] += val
        dist_fin_val[int(item["saude_financeira"])] += val
        if item.get("saude_biologica") is not None:
            dist_bio_val[int(item["saude_biologica"])] += val

    gastos_por_categoria = {
        k: round(v, 2) for k, v in sorted(por_categoria.items(), key=lambda x: x[1], reverse=True)
    }
    percentual_por_categoria = {
        k: round((v / total_gasto) * 100.0, 1) if total_gasto > 0 else 0.0
        for k, v in gastos_por_categoria.items()
    }
    gastos_por_subcategoria = {
        k: round(v, 2) for k, v in sorted(por_subcategoria.items(), key=lambda x: x[1], reverse=True)
    }

    distribuicao_financeira_valor = {
        ROTULOS_FINANCEIRO[k]: round(v, 2) for k, v in dist_fin_val.items()
    }
    distribuicao_financeira_pct = {
        ROTULOS_FINANCEIRO[k]: round((v / total_gasto) * 100.0, 1) if total_gasto > 0 else 0.0
        for k, v in dist_fin_val.items()
    }

    total_bio = sum(dist_bio_val.values())
    distribuicao_biologica_valor = {
        ROTULOS_BIOLOGICO[k]: round(v, 2) for k, v in dist_bio_val.items()
    }
    distribuicao_biologica_pct = {
        ROTULOS_BIOLOGICO[k]: round((v / total_bio) * 100.0, 1) if total_bio > 0 else 0.0
        for k, v in dist_bio_val.items()
    }

    # 4. Evolução temporal
    por_data: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for item in itens:
        por_data[str(item.get("data_compra", ""))].append(item)

    evolucao_temporal: List[Dict[str, Any]] = []
    for data_str in sorted(por_data.keys()):
        grupo = por_data[data_str]
        gasto_dia = round(sum(float(x["valor_total"]) for x in grupo), 2)
        m_fin_dia = calcular_media_ponderada(
            (float(x["saude_financeira"]), float(x["valor_total"])) for x in grupo
        )
        m_bio_dia = calcular_media_ponderada(
            (float(x["saude_biologica"]), float(x["valor_total"]))
            for x in grupo
            if x.get("saude_biologica") is not None
        )
        evolucao_temporal.append(
            {
                "data_compra": data_str,
                "valor_total": gasto_dia,
                "media_financeira": m_fin_dia,
                "media_biologica": m_bio_dia,
                "score_financeiro": converter_media_para_score(m_fin_dia),
                "score_biologico": converter_media_para_score(m_bio_dia),
            }
        )

    # 5. Detecção determinística de anomalias
    alertas: List[AlertaAnomalia] = []

    pct_superfluo = distribuicao_financeira_pct[ROTULOS_FINANCEIRO[3]]
    if pct_superfluo >= 20.0:
        alertas.append(
            AlertaAnomalia(
                tipo="excesso_superfluos",
                severidade="critico" if pct_superfluo >= 30.0 else "atencao",
                titulo=f"Gastos supérfluos em {pct_superfluo:.1f}% do total",
                descricao=(
                    f"Itens classificados como Supérfluos (Nível 3) somam "
                    f"R$ {dist_fin_val[3]:.2f} ({pct_superfluo:.1f}% do recorte). "
                    "O teto saudável recomendado é manter abaixo de 20%."
                ),
                valor_envolvido=round(dist_fin_val[3], 2),
            )
        )

    valor_ultra_alcool = (
        por_subcategoria.get("Ultraprocessados", 0.0)
        + por_subcategoria.get("Bebidas Alcoólicas", 0.0)
    )
    base_nutricional = total_bio if total_bio > 0 else total_gasto
    pct_ultra_alcool = (valor_ultra_alcool / base_nutricional) * 100.0 if base_nutricional > 0 else 0.0
    if valor_ultra_alcool > 0 and pct_ultra_alcool >= 25.0:
        alertas.append(
            AlertaAnomalia(
                tipo="excesso_ultraprocessados",
                severidade="critico" if pct_ultra_alcool >= 35.0 else "atencao",
                titulo=f"Ultraprocessados e álcool representam {pct_ultra_alcool:.1f}%",
                descricao=(
                    f"Foram gastos R$ {valor_ultra_alcool:.2f} em Ultraprocessados/Bebidas Alcoólicas "
                    f"({pct_ultra_alcool:.1f}% dos itens com impacto biológico)."
                ),
                valor_envolvido=round(valor_ultra_alcool, 2),
            )
        )

    valor_delivery = por_subcategoria.get("Delivery/Prontos", 0.0)
    pct_delivery = (valor_delivery / total_gasto) * 100.0 if total_gasto > 0 else 0.0
    if valor_delivery > 0 and pct_delivery >= 10.0:
        alertas.append(
            AlertaAnomalia(
                tipo="excesso_delivery",
                severidade="atencao",
                titulo=f"Delivery/Prontos somam R$ {valor_delivery:.2f} ({pct_delivery:.1f}%)",
                descricao=(
                    "Gastos com delivery e refeições prontas pressionam simultaneamente "
                    "o orçamento mensal e a densidade nutricional das refeições."
                ),
                valor_envolvido=round(valor_delivery, 2),
            )
        )

    alertas.extend(_detectar_anomalias_preco_historico(itens))

    # 5b. Regras positivas determinísticas (onde o usuário acertou — 0 tokens)
    destaques_positivos: List[DestaquePositivo] = []

    pct_essencial = distribuicao_financeira_pct[ROTULOS_FINANCEIRO[1]]
    if pct_essencial >= 60.0:
        destaques_positivos.append(
            DestaquePositivo(
                tipo="bom_foco_essenciais",
                eixo="financeiro",
                titulo=f"Ótimo foco em itens essenciais ({pct_essencial:.1f}%)",
                descricao=(
                    f"Itens Essenciais (Nível 1) representam R$ {dist_fin_val[1]:.2f} "
                    f"({pct_essencial:.1f}% do total gasto), mantendo uma base financeira sólida."
                ),
                valor_envolvido=round(dist_fin_val[1], 2),
            )
        )

    if pct_superfluo < 20.0:
        destaques_positivos.append(
            DestaquePositivo(
                tipo="superfluos_sob_controle",
                eixo="financeiro",
                titulo=f"Supérfluos sob controle ({pct_superfluo:.1f}%)",
                descricao=(
                    f"Itens Supérfluos (Nível 3) ficaram em R$ {dist_fin_val[3]:.2f} "
                    f"({pct_superfluo:.1f}%), abaixo do teto recomendado de 20%."
                ),
                valor_envolvido=round(dist_fin_val[3], 2),
            )
        )

    if total_bio > 0:
        pct_benefico = distribuicao_biologica_pct[ROTULOS_BIOLOGICO[1]]
        if pct_benefico >= 50.0:
            destaques_positivos.append(
                DestaquePositivo(
                    tipo="boa_base_nutricional",
                    eixo="biologico",
                    titulo=f"Excelente base nutritiva ({pct_benefico:.1f}%)",
                    descricao=(
                        f"Itens Benéficos/in natura (Nível 1) somam R$ {dist_bio_val[1]:.2f} "
                        f"({pct_benefico:.1f}% dos itens com impacto biológico)."
                    ),
                    valor_envolvido=round(dist_bio_val[1], 2),
                )
            )

        if pct_ultra_alcool < 20.0:
            destaques_positivos.append(
                DestaquePositivo(
                    tipo="baixo_ultraprocessados",
                    eixo="biologico",
                    titulo=f"Baixo peso de ultraprocessados e álcool ({pct_ultra_alcool:.1f}%)",
                    descricao=(
                        f"Ultraprocessados e bebidas alcoólicas ficaram em R$ {valor_ultra_alcool:.2f} "
                        f"({pct_ultra_alcool:.1f}% dos itens biológicos), abaixo de 20%."
                    ),
                    valor_envolvido=round(valor_ultra_alcool, 2),
                )
            )

    # 6. Rankings de ofensores (Nível 3) e acertos (Nível 1) agrupados por nome_limpo
    def _agrupar_itens_ranking(filtro_fn) -> List[ItemOfensor]:
        agrupados: Dict[str, Dict[str, Any]] = {}
        for i in itens:
            if not filtro_fn(i):
                continue
            chave = i["nome_limpo"]
            if chave not in agrupados:
                agrupados[chave] = {
                    "nome_limpo": i["nome_limpo"],
                    "categoria_macro": i["categoria_macro"],
                    "subcategoria": i["subcategoria"],
                    "valor_total": 0.0,
                    "saude_financeira": int(i["saude_financeira"]),
                    "saude_biologica": int(i["saude_biologica"]) if i.get("saude_biologica") is not None else None,
                }
            agrupados[chave]["valor_total"] += float(i["valor_total"])
        ordenados = sorted(agrupados.values(), key=lambda x: x["valor_total"], reverse=True)[:5]
        return [
            ItemOfensor(
                nome_limpo=x["nome_limpo"],
                categoria_macro=x["categoria_macro"],
                subcategoria=x["subcategoria"],
                valor_total=round(x["valor_total"], 2),
                saude_financeira=x["saude_financeira"],
                saude_biologica=x["saude_biologica"],
            )
            for x in ordenados
        ]

    top_ofensores_financeiros = _agrupar_itens_ranking(lambda i: int(i["saude_financeira"]) == 3)
    top_ofensores_biologicos = _agrupar_itens_ranking(
        lambda i: i.get("saude_biologica") is not None and int(i["saude_biologica"]) == 3
    )
    top_acertos_financeiros = _agrupar_itens_ranking(lambda i: int(i["saude_financeira"]) == 1)
    top_acertos_biologicos = _agrupar_itens_ranking(
        lambda i: i.get("saude_biologica") is not None and int(i["saude_biologica"]) == 1
    )

    return {
        "recorte_label": recorte_label,
        "periodo": periodo,
        "total_gasto": total_gasto,
        "total_notas": total_notas,
        "total_itens": total_itens,
        "ticket_medio": ticket_medio,
        "media_saude_financeira": media_fin,
        "score_financeiro_100": converter_media_para_score(media_fin),
        "media_saude_biologica": media_bio,
        "score_biologico_100": converter_media_para_score(media_bio),
        "itens_biologia_aplicaveis": len(itens_bio),
        "itens_biologia_na": itens_bio_na,
        "gastos_por_categoria": gastos_por_categoria,
        "percentual_por_categoria": percentual_por_categoria,
        "gastos_por_subcategoria": gastos_por_subcategoria,
        "distribuicao_financeira_valor": distribuicao_financeira_valor,
        "distribuicao_financeira_pct": distribuicao_financeira_pct,
        "distribuicao_biologica_valor": distribuicao_biologica_valor,
        "distribuicao_biologica_pct": distribuicao_biologica_pct,
        "evolucao_temporal": evolucao_temporal,
        "alertas": alertas,
        "destaques_positivos": destaques_positivos,
        "top_ofensores_financeiros": top_ofensores_financeiros,
        "top_ofensores_biologicos": top_ofensores_biologicos,
        "top_acertos_financeiros": top_acertos_financeiros,
        "top_acertos_biologicos": top_acertos_biologicos,
        "economia_cache": economia_cache,
    }


def montar_resumo_agregado(metricas: Dict[str, Any]) -> ResumoAgregadoIA:
    """Constrói o JSON compacto agregado para a Fase 2 da IA (sem enviar listas brutas)."""
    top_subcats = dict(list(metricas.get("gastos_por_subcategoria", {}).items())[:8])
    alertas_texto = [f"[{a.severidade.upper()}] {a.titulo}: {a.descricao}" for a in metricas.get("alertas", [])]

    return ResumoAgregadoIA(
        recorte=metricas["recorte_label"],
        periodo=metricas["periodo"],
        total_gasto=metricas["total_gasto"],
        total_notas=metricas["total_notas"],
        total_itens=metricas["total_itens"],
        gastos_por_categoria=metricas["gastos_por_categoria"],
        percentual_por_categoria=metricas["percentual_por_categoria"],
        gastos_por_subcategoria_top=top_subcats,
        distribuicao_financeira_pct=metricas["distribuicao_financeira_pct"],
        distribuicao_biologica_pct=metricas["distribuicao_biologica_pct"],
        media_saude_financeira=metricas["media_saude_financeira"],
        media_saude_biologica=metricas["media_saude_biologica"],
        itens_biologia_na=metricas["itens_biologia_na"],
        alertas_anomalias=alertas_texto,
        top_ofensores_financeiros=metricas["top_ofensores_financeiros"],
        top_ofensores_biologicos=metricas["top_ofensores_biologicos"],
    )
