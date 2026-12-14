"""Dashboard principal do Monitor Inteligente de Gastos (NFC-e) em Streamlit com Cross-Filtering."""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List

import pandas as pd
import streamlit as st

from src.ai.advisor import GeradorParecerAnalitico
from src.ai.categorizer import CategorizadorProdutos
from src.analytics.metrics import (
    ROTULOS_BIOLOGICO,
    ROTULOS_FINANCEIRO,
    aplicar_filtros_cruzados,
    calcular_metricas_dashboard,
    extrair_filtros_selecao_plotly,
    filtrar_itens,
    montar_resumo_agregado,
)
from src.config import load_settings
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
    renderizar_alertas,
)
from src.ui.ingestion_panel import renderizar_painel_ingestao

st.set_page_config(
    page_title="Monitor Inteligente de Gastos (NFC-e)",
    page_icon="🧾",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _obter_chaves_cross_filter() -> Dict[str, str]:
    """Gera chaves versionadas para os gráficos clicáveis, permitindo reset limpo via botão."""
    seq = int(st.session_state.setdefault("cf_reset_seq", 0))
    return {
        "fin": f"cf_chart_fin_{seq}",
        "bio": f"cf_chart_bio_{seq}",
        "cat": f"cf_chart_cat_{seq}",
        "subcat": f"cf_chart_subcat_{seq}",
        "tempo": f"cf_chart_tempo_{seq}",
    }


def _limpar_selecoes_cross_filter() -> None:
    """Zera todas as seleções ativas dos gráficos incrementando a versão das chaves."""
    chaves_atuais = _obter_chaves_cross_filter()
    for chave in chaves_atuais.values():
        st.session_state.pop(chave, None)
    st.session_state["cf_reset_seq"] = int(st.session_state.get("cf_reset_seq", 0)) + 1
    st.session_state["cf_active_filters"] = {
        "saude_financeira": [],
        "saude_biologica": [],
        "categoria_macro": [],
        "subcategoria": [],
        "data_compra": [],
    }


def _montar_badges_cross_filter(filtros_cf: Dict[str, List[Any]]) -> List[str]:
    """Cria rótulos legíveis para a faixa de filtros ativos abaixo dos KPIs."""
    badges: List[str] = []
    if filtros_cf.get("saude_financeira"):
        nomes = ", ".join(ROTULOS_FINANCEIRO[n] for n in filtros_cf["saude_financeira"])
        badges.append(f"💰 Saúde Financeira: {nomes}")
    if filtros_cf.get("saude_biologica"):
        nomes = ", ".join(ROTULOS_BIOLOGICO[n] for n in filtros_cf["saude_biologica"])
        badges.append(f"🥗 Saúde Biológica: {nomes}")
    if filtros_cf.get("categoria_macro"):
        badges.append(f"🏷️ Categoria: {', '.join(filtros_cf['categoria_macro'])}")
    if filtros_cf.get("subcategoria"):
        badges.append(f"📂 Subcategoria: {', '.join(filtros_cf['subcategoria'])}")
    if filtros_cf.get("data_compra"):
        badges.append(f"📅 Data: {', '.join(filtros_cf['data_compra'])}")
    return badges


def main() -> None:
    aplicar_estilos_customizados()
    settings = load_settings()
    db = DatabaseManager(settings.database_path)

    # Lê seleções ativas dos gráficos ANTES de calcular quaisquer métricas/KPIs
    cf_keys = _obter_chaves_cross_filter()
    filtros_cf = extrair_filtros_selecao_plotly(
        estado_fin=st.session_state.get(cf_keys["fin"]),
        estado_bio=st.session_state.get(cf_keys["bio"]),
        estado_cat=st.session_state.get(cf_keys["cat"]),
        estado_subcat=st.session_state.get(cf_keys["subcat"]),
        estado_tempo=st.session_state.get(cf_keys["tempo"]),
    )
    st.session_state["cf_active_filters"] = filtros_cf
    badges_cf = _montar_badges_cross_filter(filtros_cf)
    tem_cross_filter = bool(badges_cf)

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

    if usar_mock:
        st.sidebar.markdown(
            '<span class="badge-mode badge-mock">🧪 Modo Demonstração (Mock)</span>',
            unsafe_allow_html=True,
        )
    else:
        st.sidebar.markdown(
            f'<span class="badge-mode badge-gemini">✨ Gemini API ({settings.gemini_model})</span>',
            unsafe_allow_html=True,
        )

    categorizador = CategorizadorProdutos(
        db=db,
        api_key=api_key_efetiva,
        model=settings.gemini_model,
        usar_mock=usar_mock,
    )
    advisor = GeradorParecerAnalitico(
        db=db,
        api_key=api_key_efetiva,
        model=settings.gemini_model,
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

    datas_disponiveis = sorted({i["data_compra"] for i in itens_base_recorte if i.get("data_compra")})
    data_inicio_str = None
    data_fim_str = None
    if len(datas_disponiveis) >= 2:
        d_min = date.fromisoformat(datas_disponiveis[0])
        d_max = date.fromisoformat(datas_disponiveis[-1])
        intervalo = st.sidebar.date_input(
            "Período das Compras",
            value=(d_min, d_max),
            min_value=d_min,
            max_value=d_max,
        )
        if isinstance(intervalo, tuple) and len(intervalo) == 2:
            data_inicio_str = intervalo[0].isoformat()
            data_fim_str = intervalo[1].isoformat()

    # ==========================================================================
    # CABEÇALHO PRINCIPAL
    # ==========================================================================
    st.title("Monitor Inteligente de Gastos (NFC-e)")
    st.caption(
        "Pipeline de IA em 2 Fases (Cache + Batching com Structured Outputs + Camada Determinística Python/SQL) "
        "com filtragem cruzada interativa nos gráficos."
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
                    for nota_ex in obter_notas_exemplo():
                        categorizador.processar_nota(nota_ex)
                st.rerun()
        return

    # 1) Base filtrada pelos controles da sidebar (Mercado vs Geral, Categorias, Datas)
    itens_sidebar = filtrar_itens(
        todos_itens,
        recorte=recorte_key,
        categorias=categorias_selecionadas if categorias_disponiveis else None,
        data_inicio=data_inicio_str,
        data_fim=data_fim_str,
    )

    # 2) Base final combinando Sidebar + TODOS os filtros de clique (Cross-Filtering)
    itens_filtrados = aplicar_filtros_cruzados(itens_sidebar, filtros_cf)

    recorte_efetivo_label = (
        f"{recorte_opcao} [Filtrado: {' | '.join(badges_cf)}]"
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
    # CARDS KPI PRINCIPAIS (recalculados instantaneamente pelo cross-filtering)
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
        m_fin = metricas["media_saude_financeira"]
        s_fin = metricas["score_financeiro_100"]
        st.metric(
            label="Saúde Financeira (1–3)",
            value=f"{m_fin:.2f} / 3,00" if metricas["total_itens"] else "—",
            delta=f"Score {s_fin:.0f}/100 • {descrever_nivel_saude(m_fin if metricas['total_itens'] else None)}",
            delta_color="normal" if (s_fin or 0) >= 60 else "inverse",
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
                else f"{metricas['itens_biologia_na']} item(ns) N/A"
            ),
            delta_color="normal" if (s_bio or 0) >= 60 else "inverse",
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
    # FAIXA DE DESTAQUE DO CROSS-FILTERING (logo abaixo dos KPIs)
    # ==========================================================================
    if tem_cross_filter:
        with st.container(border=True):
            col_cf_txt, col_cf_btn = st.columns([2.6, 1.4], vertical_alignment="center")
            with col_cf_txt:
                chips_html = "".join(f'<span class="cf-chip">{badge}</span>' for badge in badges_cf)
                st.markdown(
                    f"**🎯 Filtros de clique ativos (Cross-Filtering):**<br>{chips_html}",
                    unsafe_allow_html=True,
                )
            with col_cf_btn:
                st.button(
                    "🧹 Limpar seleção dos gráficos",
                    key="btn_clear_cross_filter",
                    type="secondary",
                    width="stretch",
                    on_click=_limpar_selecoes_cross_filter,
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
    # ABA 1: VISÃO GERAL & SAÚDE (todos os gráficos clicáveis com cross-filtering)
    # --------------------------------------------------------------------------
    with aba_visao:
        if not itens_sidebar:
            st.warning("Nenhum item encontrado para os filtros da barra lateral.")
        else:
            if not itens_filtrados and tem_cross_filter:
                st.warning(
                    "A combinação atual de cliques nos gráficos não possui itens correspondentes. "
                    "Clique em **Limpar seleção dos gráficos** acima para restaurar a visualização."
                )

            # Cada gráfico recebe os itens filtrados por TODOS os OUTROS gráficos (estilo Power BI),
            # mantendo suas próprias barras visíveis e destacadas para facilitar troca/desseleção.
            m_fin_chart = calcular_metricas_dashboard(
                aplicar_filtros_cruzados(itens_sidebar, filtros_cf, excluir_eixo="saude_financeira"),
                recorte_label=recorte_opcao,
            )
            m_bio_chart = calcular_metricas_dashboard(
                aplicar_filtros_cruzados(itens_sidebar, filtros_cf, excluir_eixo="saude_biologica"),
                recorte_label=recorte_opcao,
            )
            m_cat_chart = calcular_metricas_dashboard(
                aplicar_filtros_cruzados(itens_sidebar, filtros_cf, excluir_eixo="categoria_macro"),
                recorte_label=recorte_opcao,
            )
            m_subcat_chart = calcular_metricas_dashboard(
                aplicar_filtros_cruzados(itens_sidebar, filtros_cf, excluir_eixo="subcategoria"),
                recorte_label=recorte_opcao,
            )
            m_tempo_chart = calcular_metricas_dashboard(
                aplicar_filtros_cruzados(itens_sidebar, filtros_cf, excluir_eixo="data_compra"),
                recorte_label=recorte_opcao,
            )

            col_g1, col_g2 = st.columns(2)
            with col_g1:
                fig_fin = grafico_barras_saude(
                    m_fin_chart["distribuicao_financeira_valor"],
                    m_fin_chart["distribuicao_financeira_pct"],
                    titulo="💰 Distribuição — Saúde Financeira",
                    media=metricas["media_saude_financeira"] if metricas["total_itens"] else None,
                    niveis_selecionados=filtros_cf["saude_financeira"],
                )
                st.plotly_chart(
                    fig_fin,
                    width="stretch",
                    key=cf_keys["fin"],
                    on_select="rerun",
                    selection_mode="points",
                )

            with col_g2:
                if m_bio_chart["media_saude_biologica"] is not None:
                    fig_bio = grafico_barras_saude(
                        m_bio_chart["distribuicao_biologica_valor"],
                        m_bio_chart["distribuicao_biologica_pct"],
                        titulo="🥗 Distribuição — Saúde Biológica (sem itens N/A)",
                        media=metricas["media_saude_biologica"],
                        niveis_selecionados=filtros_cf["saude_biologica"],
                    )
                    st.plotly_chart(
                        fig_bio,
                        width="stretch",
                        key=cf_keys["bio"],
                        on_select="rerun",
                        selection_mode="points",
                    )
                    st.caption(
                        f"ℹ️ {metricas['itens_biologia_na']} item(ns) com `saude_biologica = NULL` "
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
                    selecionados=filtros_cf["categoria_macro"],
                )
                st.plotly_chart(
                    fig_cat,
                    width="stretch",
                    key=cf_keys["cat"],
                    on_select="rerun",
                    selection_mode="points",
                )

            with col_c2:
                fig_subcat = grafico_barras_horizontais(
                    m_subcat_chart["gastos_por_subcategoria"],
                    titulo="📂 Top Subcategorias por Gasto",
                    cor_principal="#8B5CF6",
                    top_n=8,
                    selecionados=filtros_cf["subcategoria"],
                )
                st.plotly_chart(
                    fig_subcat,
                    width="stretch",
                    key=cf_keys["subcat"],
                    on_select="rerun",
                    selection_mode="points",
                )

            if len(m_tempo_chart["evolucao_temporal"]) >= 1:
                fig_tempo = grafico_evolucao_temporal(
                    m_tempo_chart["evolucao_temporal"],
                    datas_selecionadas=filtros_cf["data_compra"],
                )
                st.plotly_chart(
                    fig_tempo,
                    width="stretch",
                    key=cf_keys["tempo"],
                    on_select="rerun",
                    selection_mode="points",
                )

            st.subheader("🚨 Alertas e Anomalias (Camada Determinística — 0 Tokens)")
            renderizar_alertas(metricas["alertas"])

            col_of1, col_of2 = st.columns(2)
            with col_of1:
                st.markdown("**💸 Top Ofensores Financeiros (Nível 3 — Supérfluos)**")
                if metricas["top_ofensores_financeiros"]:
                    df_of_fin = pd.DataFrame([o.model_dump() for o in metricas["top_ofensores_financeiros"]])
                    df_of_fin = df_of_fin[["nome_limpo", "subcategoria", "valor_total"]].rename(
                        columns={"nome_limpo": "Produto", "subcategoria": "Subcategoria", "valor_total": "Gasto (R$)"}
                    )
                    st.dataframe(df_of_fin, width="stretch", hide_index=True)
                else:
                    st.caption("Nenhum item supérfluo (Nível 3) neste recorte.")

            with col_of2:
                st.markdown("**🍔 Top Ofensores Biológicos (Nível 3 — Prejudiciais)**")
                if metricas["top_ofensores_biologicos"]:
                    df_of_bio = pd.DataFrame([o.model_dump() for o in metricas["top_ofensores_biologicos"]])
                    df_of_bio = df_of_bio[["nome_limpo", "subcategoria", "valor_total"]].rename(
                        columns={"nome_limpo": "Produto", "subcategoria": "Subcategoria", "valor_total": "Gasto (R$)"}
                    )
                    st.dataframe(df_of_bio, width="stretch", hide_index=True)
                else:
                    st.caption("Nenhum item prejudicial (Nível 3) neste recorte.")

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
                f"**{'Mock Analítico (0 tokens)' if usar_mock else f'Gemini API ({settings.gemini_model})'}**"
            )

        if gerar_clicado:
            with st.spinner("Gerando diagnóstico financeiro e nutricional sobre o JSON agregado..."):
                try:
                    advisor.gerar_parecer(resumo_agregado)
                    st.success("Parecer analítico atualizado e salvo no histórico!")
                except Exception as exc:
                    st.error(f"Erro ao gerar parecer via Gemini API: {exc}")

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
        df_notas = pd.DataFrame(todas_notas)[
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
        st.dataframe(df_notas, width="stretch", hide_index=True)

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
                _limpar_selecoes_cross_filter()
                st.rerun()
        with col_del3:
            st.write("")
            st.write("")
            if st.button("♻️ Limpar Tudo (incl. Cache)", width="stretch"):
                db.limpar_dados_transacionais(limpar_cache=True)
                _limpar_selecoes_cross_filter()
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


if __name__ == "__main__":
    main()
