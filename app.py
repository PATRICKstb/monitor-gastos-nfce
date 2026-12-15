"""Dashboard principal do Monitor Inteligente de Gastos (NFC-e) em Streamlit com Cross-Filtering (AND)."""

from __future__ import annotations

from datetime import date
import logging
import traceback
from typing import Any, Dict, List, Tuple

import pandas as pd
import streamlit as st

from src.ai.advisor import GeradorParecerAnalitico
from src.ai.categorizer import CategorizadorProdutos
from src.ai.gemini_client import GeminiResilientError, montar_fila_modelos, sanitizar_texto_erro
from src.analytics.metrics import (
    OPCOES_PERIODO,
    ROTULOS_BIOLOGICO,
    ROTULOS_FINANCEIRO,
    SLOTS_CROSS_FILTER,
    aplicar_cross_filters,
    calcular_metricas_dashboard,
    criar_cross_filters_vazios,
    extrair_valor_slot_plotly,
    filtrar_itens,
    montar_resumo_agregado,
    resolver_intervalo_periodo,
)
from src.config import SUPPORTED_GEMINI_MODELS, load_settings
from src.database.db import DatabaseManager
from src.ingestion.sample_receipts import obter_notas_exemplo
from src.ui.components import (
    aplicar_estilos_customizados,
    descrever_nivel_saude,
    formatar_brl,
    grafico_barras_horizontais,
    grafico_barras_saude,
    grafico_cache_por_nota,
    grafico_evolucao_temporal,
    renderizar_diagnostico_deterministico,
    renderizar_tabela_ranking,
)
from src.ui.ingestion_panel import renderizar_painel_ingestao

st.set_page_config(
    page_title="Monitor Inteligente de Gastos (NFC-e)",
    page_icon="🧾",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _garantir_estado_cross_filter() -> None:
    """Inicializa `cross_filters` e `chart_versions` independentes por slot no `session_state`."""
    if "cross_filters" not in st.session_state:
        st.session_state["cross_filters"] = criar_cross_filters_vazios()
    else:
        for slot in SLOTS_CROSS_FILTER:
            st.session_state["cross_filters"].setdefault(slot, None)

    if "chart_versions" not in st.session_state:
        st.session_state["chart_versions"] = {slot: 0 for slot in SLOTS_CROSS_FILTER}
    else:
        for slot in SLOTS_CROSS_FILTER:
            st.session_state["chart_versions"].setdefault(slot, 0)


def _chart_key(slot: str) -> str:
    ver = int(st.session_state["chart_versions"][slot])
    return f"chart_{slot}_v{ver}"


def _criar_callback_selecao(slot: str, chart_key: str):
    """Cria o callback `on_select` sem argumentos extras (exigido por `st.plotly_chart`).

    - Atualiza APENAS `cross_filters[slot]` preservando os demais filtros ativos (lógica E / AND).
    - Se `selection['points']` vier vazio, limpa apenas `cross_filters[slot] = None`.
    """

    def _callback() -> None:
        estado = st.session_state.get(chart_key)
        valor = extrair_valor_slot_plotly(slot, estado)
        st.session_state["cross_filters"][slot] = valor

    return _callback


def _remover_filtro_slot(slot: str) -> None:
    """Remove um filtro individual pelo chip '✕' e reseta a seleção visual APENAS daquele gráfico."""
    ver_atual = int(st.session_state["chart_versions"][slot])
    st.session_state.pop(f"chart_{slot}_v{ver_atual}", None)
    st.session_state["cross_filters"][slot] = None
    st.session_state["chart_versions"][slot] = ver_atual + 1


def _limpar_todos_cross_filters() -> None:
    """Zera todos os filtros ativos de clique e incrementa todas as versões dos gráficos."""
    for slot in SLOTS_CROSS_FILTER:
        ver_atual = int(st.session_state["chart_versions"][slot])
        st.session_state.pop(f"chart_{slot}_v{ver_atual}", None)
        st.session_state["cross_filters"][slot] = None
        st.session_state["chart_versions"][slot] = ver_atual + 1


def _formatar_valor_chip(slot: str, valor: Any) -> str:
    itens = valor if isinstance(valor, list) else [valor]
    if slot == "fin":
        return ", ".join(ROTULOS_FINANCEIRO.get(int(v), str(v)) for v in itens)
    if slot == "bio":
        return ", ".join(ROTULOS_BIOLOGICO.get(int(v), str(v)) for v in itens)
    return ", ".join(str(v) for v in itens)


def _obter_chips_ativos(cross_filters: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Retorna lista de `(slot, rotulo_chip)` para todos os filtros de clique ativos."""
    prefixos = {
        "fin": "💰 Saúde Financeira",
        "bio": "🥗 Saúde Biológica",
        "cat": "🏷️ Categoria",
        "subcat": "📂 Subcategoria",
        "data": "📅 Data",
    }
    chips: List[Tuple[str, str]] = []
    for slot in SLOTS_CROSS_FILTER:
        valor = cross_filters.get(slot)
        if valor is not None:
            chips.append((slot, f"{prefixos[slot]}: {_formatar_valor_chip(slot, valor)}"))
    return chips


def main() -> None:
    aplicar_estilos_customizados()
    _garantir_estado_cross_filter()

    settings = load_settings()
    db = DatabaseManager(settings.database_path)

    cross_filters: Dict[str, Any] = st.session_state["cross_filters"]
    chips_ativos = _obter_chips_ativos(cross_filters)
    tem_cross_filter = bool(chips_ativos)

    # ==========================================================================
    # SIDEBAR — Configuração da IA, Recorte Principal, Filtros e Ingestão
    # ==========================================================================
    st.sidebar.title("🧾 Monitor NFC-e")

    chave_sessao = st.sidebar.text_input(
        "GEMINI_API_KEY (opcional na sessão)",
        value="",
        type="password",
        help="Se vazio, usa a chave do arquivo .env. Sem chave, opera automaticamente em Modo Demonstração (Mock).",
    )
    api_key_efetiva = chave_sessao.strip() or settings.gemini_api_key
    forcar_mock = st.sidebar.toggle(
        "Modo Demonstração (Mock / Offline)",
        value=not bool(api_key_efetiva),
        help="Permite testar toda a interface, cache e parecer analítico sem gastar tokens da API.",
    )
    usar_mock = forcar_mock or not bool(api_key_efetiva)

    opcoes_modelo = montar_fila_modelos(
        settings.gemini_model,
        (*settings.gemini_fallback_models, *SUPPORTED_GEMINI_MODELS),
    )
    with st.sidebar.expander("⚙️ Modelo Gemini & Fallback", expanded=False):
        modelo_selecionado = st.selectbox(
            "Modelo principal (em sessão)",
            options=opcoes_modelo,
            index=0,
            key="select_gemini_model",
            help="Troque o modelo sem editar o .env. Em caso de erro 503/429, os demais modelos entram automaticamente como fallback.",
        )
        fallbacks_efetivos = [
            m
            for m in montar_fila_modelos(modelo_selecionado, (*settings.gemini_fallback_models, *SUPPORTED_GEMINI_MODELS))
            if m != modelo_selecionado
        ][:1]
        st.caption(f"Fallback automático (máx. 2 modelos): `{modelo_selecionado} → {' → '.join(fallbacks_efetivos)}`")

    if usar_mock:
        st.sidebar.markdown(
            '<span class="badge-mode badge-mock">🧪 Modo Demonstração (Mock)</span>',
            unsafe_allow_html=True,
        )
    else:
        st.sidebar.markdown(
            f'<span class="badge-mode badge-gemini">✨ Gemini API ({modelo_selecionado})</span>',
            unsafe_allow_html=True,
        )

    categorizador = CategorizadorProdutos(
        db=db,
        api_key=api_key_efetiva,
        model=modelo_selecionado,
        fallback_models=fallbacks_efetivos,
        usar_mock=usar_mock,
    )
    advisor = GeradorParecerAnalitico(
        db=db,
        api_key=api_key_efetiva,
        model=modelo_selecionado,
        fallback_models=fallbacks_efetivos,
        usar_mock=usar_mock,
    )

    st.sidebar.divider()
    houve_ingestao = renderizar_painel_ingestao(categorizador)
    if houve_ingestao:
        st.rerun()

    # Dados do banco
    todos_itens = db.listar_itens_detalhados()
    todas_notas = db.listar_notas()
    metricas_ia = db.obter_metricas_ia()
    cache_produtos = db.listar_cache_produtos()

    # Filtros da sidebar (funcionam em conjunto com o cross-filtering)
    st.sidebar.divider()
    st.sidebar.subheader("🎯 Recorte e Filtros")

    recorte_opcao = st.sidebar.radio(
        "Visão Principal",
        options=[
            "🛒 Mercado (Financeiro + Nutricional)",
            "🌐 Geral (Todos os Gastos)",
        ],
        index=0,
        help="A visão padrão destaca Mercado (alimentação e limpeza/mercado). Alterne para Geral para incluir Farmácia, Casa, Eletrônicos e Lazer.",
    )
    recorte_key = "mercado" if recorte_opcao.startswith("🛒") else "geral"

    itens_base_recorte = filtrar_itens(todos_itens, recorte=recorte_key)
    categorias_disponiveis = sorted({i["categoria_macro"] for i in itens_base_recorte})
    categorias_selecionadas = st.sidebar.multiselect(
        "Filtrar Categorias Macro",
        options=categorias_disponiveis,
        default=categorias_disponiveis,
    )

    datas_disponiveis = sorted({str(n["data_compra"]) for n in todas_notas if n.get("data_compra")})
    periodo_opcao = st.sidebar.selectbox(
        "Período de Tempo",
        options=list(OPCOES_PERIODO),
        index=0,
        key="select_periodo_rapido",
        help="Filtra globalmente KPIs, gráficos, diagnóstico determinístico, histórico e o JSON da IA (Fase 2).",
    )
    data_inicio_str, data_fim_str = resolver_intervalo_periodo(periodo_opcao)

    if periodo_opcao == "Personalizado":
        if datas_disponiveis:
            d_min = date.fromisoformat(datas_disponiveis[0])
            d_max = date.fromisoformat(datas_disponiveis[-1])
            intervalo = st.sidebar.date_input(
                "Intervalo Personalizado",
                value=(d_min, d_max),
                min_value=d_min,
                max_value=d_max,
                key="input_periodo_personalizado",
            )
            if isinstance(intervalo, tuple) and len(intervalo) == 2:
                data_inicio_str = intervalo[0].isoformat()
                data_fim_str = intervalo[1].isoformat()
            elif isinstance(intervalo, tuple) and len(intervalo) == 1:
                data_inicio_str = intervalo[0].isoformat()
                data_fim_str = intervalo[0].isoformat()
            elif isinstance(intervalo, date):
                data_inicio_str = intervalo.isoformat()
                data_fim_str = intervalo.isoformat()
        else:
            st.sidebar.caption("Importe ao menos uma nota para selecionar datas personalizadas.")
    elif data_inicio_str and data_fim_str:
        st.sidebar.caption(f"Intervalo ativo: `{data_inicio_str}` a `{data_fim_str}`")

    # ==========================================================================
    # CABEÇALHO PRINCIPAL
    # ==========================================================================
    st.title("Monitor Inteligente de Gastos (NFC-e)")
    st.caption(
        "Pipeline de IA em 2 Fases (Cache + Batching com Structured Outputs + Camada Determinística Python/SQL) "
        "com filtragem cruzada múltipla (AND) interativa nos gráficos."
    )

    # Estado vazio inicial (onboarding de 1 clique)
    if not todos_itens:
        st.info(
            "Nenhuma nota fiscal cadastrada ainda. Use o menu lateral para enviar um **QR Code**, "
            "colar uma **URL da SEFAZ-RS** ou clique abaixo para carregar **5 notas fiscais realistas de exemplo**."
        )
        col_cta, _ = st.columns([1.6, 2])
        with col_cta:
            if st.button(
                "📦 Carregar 5 Notas Fiscais de Exemplo",
                type="primary",
                width="stretch",
            ):
                with st.spinner("Importando e categorizando notas de exemplo..."):
                    try:
                        for nota_ex in obter_notas_exemplo():
                            categorizador.processar_nota(nota_ex)
                        st.rerun()
                    except GeminiResilientError as exc:
                        logging.getLogger(__name__).exception("Erro ao categorizar notas de exemplo")
                        traceback.print_exc()
                        st.error(str(exc))
                        with st.expander("Detalhes técnicos do erro", expanded=False):
                            st.code(
                                f"{type(exc).__name__}: {sanitizar_texto_erro(exc.detalhes_tecnicos or str(exc), api_key=api_key_efetiva)}",
                                language="text",
                            )
                    except Exception as exc:
                        logging.getLogger(__name__).exception("Erro inesperado ao categorizar notas de exemplo")
                        traceback.print_exc()
                        st.error(
                            "Ocorreu uma falha inesperada ao processar as notas de exemplo. "
                            "Tente novamente em instantes ou ative o Modo Demonstração (Mock) na barra lateral."
                        )
                        with st.expander("Detalhes técnicos do erro", expanded=False):
                            st.code(
                                f"{type(exc).__name__}: {sanitizar_texto_erro(str(exc), api_key=api_key_efetiva)}",
                                language="text",
                            )
        return

    # 1) Base filtrada pelos controles da sidebar (Mercado vs Geral, Categorias, Datas)
    itens_sidebar = filtrar_itens(
        todos_itens,
        recorte=recorte_key,
        categorias=categorias_selecionadas if categorias_disponiveis else None,
        data_inicio=data_inicio_str,
        data_fim=data_fim_str,
    )

    # 2) Base final combinando Sidebar + TODOS os filtros de clique ativos (lógica E / AND)
    itens_filtrados = aplicar_cross_filters(itens_sidebar, cross_filters)

    recorte_efetivo_label = (
        f"{recorte_opcao} [Filtrado: {' | '.join(lbl for _, lbl in chips_ativos)}]"
        if tem_cross_filter
        else recorte_opcao
    )

    metricas = calcular_metricas_dashboard(
        itens_filtrados,
        metricas_ia=metricas_ia,
        cache_produtos=cache_produtos,
        recorte_label=recorte_efetivo_label,
    )
    resumo_agregado = montar_resumo_agregado(metricas)

    # ==========================================================================
    # CARDS KPI PRINCIPAIS (aplicam TODOS os filtros ativos combinados, seguros para 0 itens)
    # ==========================================================================
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        st.metric(
            label=f"Total Gasto ({'Mercado' if recorte_key == 'mercado' else 'Geral'})",
            value=formatar_brl(metricas["total_gasto"]),
            delta=f"{metricas['total_notas']} nota(s) • {metricas['total_itens']} item(ns)",
            delta_color="off",
        )
    with k2:
        tem_itens = metricas["total_itens"] > 0
        m_fin = metricas["media_saude_financeira"]
        s_fin = metricas["score_financeiro_100"]
        st.metric(
            label="Saúde Financeira (1–3)",
            value=f"{m_fin:.2f} / 3,00" if tem_itens else "—",
            delta=(
                f"Score {s_fin:.0f}/100 • {descrever_nivel_saude(m_fin)}"
                if tem_itens
                else "Sem itens na interseção"
            ),
            delta_color=("normal" if (s_fin or 0) >= 60 else "inverse") if tem_itens else "off",
            help="Escala ponderada pelo valor gasto: 1 = Essencial, 2 = Questionável, 3 = Supérfluo.",
        )
    with k3:
        m_bio = metricas["media_saude_biologica"]
        s_bio = metricas["score_biologico_100"]
        st.metric(
            label="Saúde Biológica (1–3)",
            value=f"{m_bio:.2f} / 3,00" if m_bio is not None else "N/A",
            delta=(
                f"Score {s_bio:.0f}/100 • {metricas['itens_biologia_na']} N/A"
                if m_bio is not None
                else (
                    f"{metricas['itens_biologia_na']} item(ns) N/A"
                    if metricas["total_itens"] > 0
                    else "Sem itens na interseção"
                )
            ),
            delta_color=("normal" if (s_bio or 0) >= 60 else "inverse") if m_bio is not None else "off",
            help="Escala nutricional ponderada: 1 = Benéfico, 2 = Neutro, 3 = Prejudicial. Itens N/A (NULL) são sempre ignorados.",
        )
    with k4:
        eco = metricas["economia_cache"]
        st.metric(
            label="Economia do Cache",
            value=f"{eco['taxa_cache_hit_pct']:.1f}% hits",
            delta=f"{eco['total_cache_hits']} hits • ~{eco['tokens_economizados_estimados']} tokens",
            delta_color="off",
            help="Fase 1: itens reaproveitados da tabela cache_produtos com custo zero de tokens.",
        )

    # ==========================================================================
    # FAIXA DE FILTROS ATIVOS COM CHIPS NATIVOS REMOVÍVEIS "✕"
    # ==========================================================================
    if tem_cross_filter:
        with st.container(border=True):
            col_titulo, col_limpar = st.columns([2.6, 1.4], vertical_alignment="center")
            with col_titulo:
                st.markdown("**🎯 Filtros de clique ativos (Cross-Filtering — lógica E / AND):**")
            with col_limpar:
                st.button(
                    "🧹 Limpar seleção dos gráficos",
                    key="btn_clear_all_cross_filters",
                    type="secondary",
                    width="stretch",
                    on_click=_limpar_todos_cross_filters,
                )

            cols_chips = st.columns(len(chips_ativos))
            for col_chip, (slot, rotulo) in zip(cols_chips, chips_ativos):
                with col_chip:
                    st.button(
                        f"{rotulo}  ✕",
                        key=f"btn_remove_cf_{slot}",
                        width="stretch",
                        on_click=_remover_filtro_slot,
                        args=(slot,),
                        help="Clique para remover apenas este filtro e resetar a seleção do respectivo gráfico.",
                    )

    st.divider()

    # ==========================================================================
    # ABAS PRINCIPAIS DO DASHBOARD
    # ==========================================================================
    aba_visao, aba_ia, aba_cache, aba_historico = st.tabs(
        [
            "📊 Visão Geral & Saúde",
            "🤖 Parecer Analítico da IA (Fase 2)",
            "⚡ Economia de Tokens & Cache",
            "🧾 Histórico de Notas & Itens",
        ]
    )

    # --------------------------------------------------------------------------
    # ABA 1: VISÃO GERAL & SAÚDE (Cross-Filtering múltiplo com lógica E / AND)
    # --------------------------------------------------------------------------
    with aba_visao:
        if not itens_sidebar:
            st.warning("Nenhum item encontrado para os filtros da barra lateral.")
        else:
            if not itens_filtrados and tem_cross_filter:
                st.warning(
                    "A combinação atual de filtros (interseção E / AND) resultou em **0 itens**. "
                    "Remova um dos chips **✕** acima ou clique em **Limpar seleção dos gráficos**."
                )

            # Cada gráfico calcula suas barras aplicando todos os filtros ativos EXCETO o seu próprio slot
            m_fin_chart = calcular_metricas_dashboard(
                aplicar_cross_filters(itens_sidebar, cross_filters, excluir_slot="fin"),
                recorte_label=recorte_opcao,
            )
            m_bio_chart = calcular_metricas_dashboard(
                aplicar_cross_filters(itens_sidebar, cross_filters, excluir_slot="bio"),
                recorte_label=recorte_opcao,
            )
            m_cat_chart = calcular_metricas_dashboard(
                aplicar_cross_filters(itens_sidebar, cross_filters, excluir_slot="cat"),
                recorte_label=recorte_opcao,
            )
            m_subcat_chart = calcular_metricas_dashboard(
                aplicar_cross_filters(itens_sidebar, cross_filters, excluir_slot="subcat"),
                recorte_label=recorte_opcao,
            )
            m_data_chart = calcular_metricas_dashboard(
                aplicar_cross_filters(itens_sidebar, cross_filters, excluir_slot="data"),
                recorte_label=recorte_opcao,
            )

            key_fin = _chart_key("fin")
            key_bio = _chart_key("bio")
            key_cat = _chart_key("cat")
            key_subcat = _chart_key("subcat")
            key_data = _chart_key("data")

            col_g1, col_g2 = st.columns(2)
            with col_g1:
                # Subtítulo usa a média dos dados EFETIVAMENTE plotados em m_fin_chart!
                media_fin_plot = (
                    m_fin_chart["media_saude_financeira"] if m_fin_chart["total_itens"] > 0 else None
                )
                fig_fin = grafico_barras_saude(
                    m_fin_chart["distribuicao_financeira_valor"],
                    m_fin_chart["distribuicao_financeira_pct"],
                    titulo="💰 Distribuição — Saúde Financeira",
                    media=media_fin_plot,
                    niveis_selecionados=cross_filters["fin"],
                )
                st.plotly_chart(
                    fig_fin,
                    width="stretch",
                    key=key_fin,
                    on_select=_criar_callback_selecao("fin", key_fin),
                    selection_mode="points",
                )

            with col_g2:
                if m_bio_chart["media_saude_biologica"] is not None or cross_filters["bio"] is not None:
                    # Subtítulo usa a média dos dados EFETIVAMENTE plotados em m_bio_chart!
                    fig_bio = grafico_barras_saude(
                        m_bio_chart["distribuicao_biologica_valor"],
                        m_bio_chart["distribuicao_biologica_pct"],
                        titulo="🥗 Distribuição — Saúde Biológica (sem itens N/A)",
                        media=m_bio_chart["media_saude_biologica"],
                        niveis_selecionados=cross_filters["bio"],
                    )
                    st.plotly_chart(
                        fig_bio,
                        width="stretch",
                        key=key_bio,
                        on_select=_criar_callback_selecao("bio", key_bio),
                        selection_mode="points",
                    )
                    st.caption(
                        f"ℹ️ {m_bio_chart['itens_biologia_na']} item(ns) com `saude_biologica = NULL` "
                        "(ex.: limpeza, higiene, eletrônicos, casa) foram excluídos automaticamente deste gráfico e da média."
                    )
                else:
                    st.info(
                        "Todos os itens do filtro atual possuem `saude_biologica = N/A` (não aplicável). "
                        "Nenhum cálculo nutricional foi distorcido."
                    )

            col_c1, col_c2 = st.columns(2)
            with col_c1:
                fig_cat = grafico_barras_horizontais(
                    m_cat_chart["gastos_por_categoria"],
                    titulo="🏷️ Gastos por Categoria Macro",
                    cor_principal="#2563EB",
                    selecionados=cross_filters["cat"],
                )
                st.plotly_chart(
                    fig_cat,
                    width="stretch",
                    key=key_cat,
                    on_select=_criar_callback_selecao("cat", key_cat),
                    selection_mode="points",
                )

            with col_c2:
                fig_subcat = grafico_barras_horizontais(
                    m_subcat_chart["gastos_por_subcategoria"],
                    titulo="📂 Top Subcategorias por Gasto",
                    cor_principal="#8B5CF6",
                    top_n=8,
                    selecionados=cross_filters["subcat"],
                )
                st.plotly_chart(
                    fig_subcat,
                    width="stretch",
                    key=key_subcat,
                    on_select=_criar_callback_selecao("subcat", key_subcat),
                    selection_mode="points",
                )

            if len(m_data_chart["evolucao_temporal"]) >= 1:
                fig_tempo = grafico_evolucao_temporal(
                    m_data_chart["evolucao_temporal"],
                    datas_selecionadas=cross_filters["data"],
                )
                st.plotly_chart(
                    fig_tempo,
                    width="stretch",
                    key=key_data,
                    on_select=_criar_callback_selecao("data", key_data),
                    selection_mode="points",
                )

            st.subheader("🧭 Diagnóstico Determinístico — Acertos & Pontos de Atenção (0 Tokens)")
            if not itens_filtrados:
                st.info("Nenhum item na interseção atual para avaliação determinística.")
            else:
                renderizar_diagnostico_deterministico(
                    metricas["destaques_positivos"],
                    metricas["alertas"],
                )

            aba_ofensores, aba_acertos = st.tabs(
                [
                    "⚠️ Pontos de Atenção (Ofensores)",
                    "✅ Onde Você Acertou (Destaques Positivos)",
                ]
            )
            with aba_ofensores:
                col_of1, col_of2 = st.columns(2)
                with col_of1:
                    st.markdown("**💸 Top Ofensores Financeiros (Nível 3 — Supérfluos)**")
                    renderizar_tabela_ranking(
                        metricas["top_ofensores_financeiros"],
                        mensagem_vazio="Nenhum item supérfluo (Nível 3) neste recorte.",
                    )
                with col_of2:
                    st.markdown("**🍔 Top Ofensores Biológicos (Nível 3 — Prejudiciais)**")
                    renderizar_tabela_ranking(
                        metricas["top_ofensores_biologicos"],
                        mensagem_vazio="Nenhum item prejudicial (Nível 3) neste recorte.",
                    )

            with aba_acertos:
                col_ac1, col_ac2 = st.columns(2)
                with col_ac1:
                    st.markdown("**💰 Top Acertos Financeiros (Nível 1 — Essenciais)**")
                    renderizar_tabela_ranking(
                        metricas["top_acertos_financeiros"],
                        mensagem_vazio="Nenhum item essencial (Nível 1) encontrado no recorte atual.",
                    )
                with col_ac2:
                    st.markdown("**🥗 Top Acertos Biológicos (Nível 1 — Benéficos)**")
                    renderizar_tabela_ranking(
                        metricas["top_acertos_biologicos"],
                        mensagem_vazio="Nenhum item benéfico (Nível 1) encontrado no recorte atual.",
                    )

    # --------------------------------------------------------------------------
    # ABA 2: PARECER ANALÍTICO DA IA (FASE 2)
    # --------------------------------------------------------------------------
    with aba_ia:
        st.subheader("🤖 Feedback Analítico sobre Dados Agregados (Fase 2)")
        st.caption(
            "Para economizar tokens e eliminar alucinações matemáticas, a IA analítica nunca recebe listas brutas "
            "de itens — ela analisa exclusivamente o JSON compacto já calculado em Python/SQL sobre o recorte/seleção atual."
        )

        col_btn, col_info = st.columns([1.3, 2.7])
        with col_btn:
            gerar_clicado = st.button(
                "✨ Gerar / Atualizar Parecer Analítico",
                type="primary",
                width="stretch",
                disabled=not bool(itens_filtrados),
            )
        with col_info:
            st.info(
                f"Recorte ativo: **{recorte_efetivo_label}** • Modo: "
                f"**{'Mock Analítico (0 tokens)' if usar_mock else f'Gemini API ({modelo_selecionado})'}**"
            )

        if gerar_clicado:
            with st.spinner("Gerando diagnóstico financeiro e nutricional sobre o JSON agregado..."):
                try:
                    _, meta_fb = advisor.gerar_parecer(resumo_agregado)
                    if meta_fb.get("usou_fallback"):
                        st.success(
                            f"Parecer analítico atualizado via fallback automático (`{meta_fb['modelo']}`)!"
                        )
                    else:
                        st.success("Parecer analítico atualizado e salvo no histórico!")
                except GeminiResilientError as exc:
                    logging.getLogger(__name__).exception("Erro ao gerar parecer analítico")
                    traceback.print_exc()
                    st.error(str(exc))
                    with st.expander("Detalhes técnicos do erro", expanded=False):
                        st.code(
                            f"{type(exc).__name__}: {sanitizar_texto_erro(exc.detalhes_tecnicos or str(exc), api_key=api_key_efetiva)}",
                            language="text",
                        )
                except Exception as exc:
                    logging.getLogger(__name__).exception("Erro inesperado ao gerar parecer analítico")
                    traceback.print_exc()
                    st.error(
                        "Não foi possível gerar o parecer analítico no momento. "
                        "Tente novamente em instantes ou alterne para o Modo Demonstração (Mock)."
                    )
                    with st.expander("Detalhes técnicos do erro", expanded=False):
                        st.code(
                            f"{type(exc).__name__}: {sanitizar_texto_erro(str(exc), api_key=api_key_efetiva)}",
                            language="text",
                        )

        ultimo_fb = db.obter_ultimo_feedback(recorte_efetivo_label)
        if ultimo_fb:
            parecer = ultimo_fb["parecer"]
            st.caption(
                f"Último parecer gerado em `{ultimo_fb['criado_em']}` • "
                f"Modo: `{ultimo_fb['modo']}` • Modelo: `{ultimo_fb['modelo']}` • "
                f"Tokens usados: `{ultimo_fb['tokens_totais']}`"
            )
            st.markdown("### 📌 Resumo Executivo")
            st.write(parecer.resumo_executivo)

            col_p1, col_p2 = st.columns(2)
            with col_p1:
                st.markdown("### 💰 Saúde Financeira")
                st.success(parecer.saude_financeira)
            with col_p2:
                st.markdown("### 🥗 Saúde Biológica / Nutricional")
                st.info(parecer.saude_biologica)

            st.markdown("### 🎯 Plano de Ações Práticas para as Próximas Compras")
            for idx, acao in enumerate(parecer.acoes_praticas, start=1):
                st.markdown(f"{idx}. {acao}")
        else:
            st.warning("Clique em **Gerar / Atualizar Parecer Analítico** para produzir o diagnóstico deste recorte.")

        with st.expander("🔍 Inspecionar JSON Compacto enviado à IA (Fase 2)", expanded=False):
            st.code(resumo_agregado.model_dump_json(indent=2), language="json")

    # --------------------------------------------------------------------------
    # ABA 3: ECONOMIA DE TOKENS & CACHE
    # --------------------------------------------------------------------------
    with aba_cache:
        st.subheader("⚡ Painel de Economia de Tokens e Cache Local (`cache_produtos`)")
        eco = metricas["economia_cache"]

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Itens Processados", eco["total_itens_processados"])
        c2.metric("Cache Hits (0 tokens)", eco["total_cache_hits"], f"{eco['taxa_cache_hit_pct']:.1f}% de acerto")
        c3.metric("Chamadas Evitadas (Cache + Batch)", eco["chamadas_evitadas_total"], f"{eco['chamadas_api_fase1']} lote(s) executados")
        c4.metric(
            "Tokens Economizados (Est.)",
            f"~{eco['tokens_economizados_estimados']}",
            f"Reais gastos: {eco['tokens_reais_totais']}",
        )

        fig_cache = grafico_cache_por_nota(metricas_ia)
        if fig_cache is not None:
            st.plotly_chart(fig_cache, width="stretch")

        st.markdown(f"### 🗂️ Produtos Memorizados no Cache ({len(cache_produtos)})")
        if cache_produtos:
            df_cache = pd.DataFrame(cache_produtos)[
                [
                    "descricao_normalizada",
                    "nome_limpo",
                    "categoria_macro",
                    "subcategoria",
                    "saude_financeira",
                    "saude_biologica",
                    "hit_count",
                ]
            ].rename(
                columns={
                    "descricao_normalizada": "Chave Normalizada",
                    "nome_limpo": "Nome Limpo",
                    "categoria_macro": "Categoria",
                    "subcategoria": "Subcategoria",
                    "saude_financeira": "Saúde Fin.",
                    "saude_biologica": "Saúde Bio.",
                    "hit_count": "Reutilizações (Hits)",
                }
            )
            df_cache["Saúde Bio."] = df_cache["Saúde Bio."].apply(lambda v: "N/A" if pd.isna(v) else str(int(v)))
            st.dataframe(df_cache, width="stretch", hide_index=True)

    # --------------------------------------------------------------------------
    # ABA 4: HISTÓRICO DE NOTAS & ITENS
    # --------------------------------------------------------------------------
    with aba_historico:
        st.subheader("🧾 Notas Fiscais Importadas")
        notas_periodo = [
            n
            for n in todas_notas
            if (not data_inicio_str or str(n.get("data_compra") or "") >= data_inicio_str)
            and (not data_fim_str or str(n.get("data_compra") or "") <= data_fim_str)
        ]
        if notas_periodo:
            df_notas = pd.DataFrame(notas_periodo)[
                ["id", "data_compra", "estabelecimento", "categoria_estabelecimento", "qtd_itens", "valor_total", "origem"]
            ].rename(
                columns={
                    "id": "ID",
                    "data_compra": "Data",
                    "estabelecimento": "Estabelecimento",
                    "categoria_estabelecimento": "Perfil",
                    "qtd_itens": "Itens",
                    "valor_total": "Total (R$)",
                    "origem": "Origem",
                }
            )
            df_notas["Total (R$)"] = df_notas["Total (R$)"].apply(lambda v: formatar_brl(float(v)))
            st.dataframe(df_notas, width="stretch", hide_index=True)
        else:
            st.info("Nenhuma nota fiscal encontrada no período selecionado.")

        col_del1, col_del2, col_del3 = st.columns([2, 1, 1.3])
        with col_del1:
            opcoes_del = {
                f"#{n['id']} — {n['data_compra']} | {n['estabelecimento']} ({formatar_brl(n['valor_total'])})": n["id"]
                for n in todas_notas
            }
            nota_sel_del = st.selectbox("Selecionar nota para exclusão:", options=list(opcoes_del.keys()))
        with col_del2:
            st.write("")
            st.write("")
            if st.button("🗑️ Excluir Nota", width="stretch"):
                db.excluir_nota(opcoes_del[nota_sel_del])
                _limpar_todos_cross_filters()
                st.rerun()
        with col_del3:
            st.write("")
            st.write("")
            if st.button("♻️ Limpar Tudo (incl. Cache)", width="stretch"):
                db.limpar_dados_transacionais(limpar_cache=True)
                _limpar_todos_cross_filters()
                st.rerun()

        st.divider()
        st.subheader("📋 Itens Detalhados no Recorte Atual")
        busca_item = st.text_input("Buscar por produto, sigla original ou subcategoria:", placeholder="Ex: arroz, refrig, cabo...")

        if itens_filtrados:
            df_itens = pd.DataFrame(itens_filtrados)[
                [
                    "data_compra",
                    "estabelecimento",
                    "descricao_bruta",
                    "nome_limpo",
                    "categoria_macro",
                    "subcategoria",
                    "quantidade",
                    "unidade",
                    "valor_total",
                    "saude_financeira",
                    "saude_biologica",
                    "origem_classificacao",
                ]
            ].rename(
                columns={
                    "data_compra": "Data",
                    "estabelecimento": "Estabelecimento",
                    "descricao_bruta": "Sigla Cupom",
                    "nome_limpo": "Nome Limpo",
                    "categoria_macro": "Categoria",
                    "subcategoria": "Subcategoria",
                    "quantidade": "Qtd",
                    "unidade": "Un",
                    "valor_total": "Total (R$)",
                    "saude_financeira": "Saúde Fin.",
                    "saude_biologica": "Saúde Bio.",
                    "origem_classificacao": "Origem IA",
                }
            )
            df_itens["Total (R$)"] = df_itens["Total (R$)"].apply(lambda v: formatar_brl(float(v)))
            df_itens["Saúde Bio."] = df_itens["Saúde Bio."].apply(lambda v: "N/A" if pd.isna(v) else str(int(v)))

            if busca_item.strip():
                termo = busca_item.strip().lower()
                mask = (
                    df_itens["Nome Limpo"].str.lower().str.contains(termo, na=False)
                    | df_itens["Sigla Cupom"].str.lower().str.contains(termo, na=False)
                    | df_itens["Subcategoria"].str.lower().str.contains(termo, na=False)
                )
                df_itens = df_itens[mask]

            st.dataframe(df_itens, width="stretch", hide_index=True)
        else:
            st.info("Nenhum item corresponde à combinação atual de filtros.")


if __name__ == "__main__":
    main()
