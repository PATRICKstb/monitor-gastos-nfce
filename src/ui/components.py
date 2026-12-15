"""Componentes visuais e gráficos Plotly (com suporte a cross-filtering) para o dashboard Streamlit."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

CORES_SAUDE = {
    "1 - Essencial": "#10B981",
    "2 - Questionável": "#F59E0B",
    "3 - Supérfluo": "#EF4444",
    "1 - Benéfico": "#10B981",
    "2 - Neutro": "#F59E0B",
    "3 - Prejudicial": "#EF4444",
}

NIVEL_POR_ROTULO = {
    "1 - Essencial": 1,
    "2 - Questionável": 2,
    "3 - Supérfluo": 3,
    "1 - Benéfico": 1,
    "2 - Neutro": 2,
    "3 - Prejudicial": 3,
}


def formatar_brl(valor: float) -> str:
    """Formata um número float em moeda brasileira (R$ 1.234,56)."""
    texto = f"{valor:,.2f}"
    return "R$ " + texto.replace(",", "X").replace(".", ",").replace("X", ".")


def descrever_nivel_saude(media: Optional[float]) -> str:
    """Retorna um rótulo qualitativo curto para a média 1..3 (menor = melhor)."""
    if media is None:
        return "Sem itens aplicáveis"
    if media <= 1.45:
        return "Excelente"
    if media <= 1.95:
        return "Equilibrado"
    if media <= 2.40:
        return "Atenção"
    return "Crítico"


def aplicar_estilos_customizados() -> None:
    """Injeta CSS sutil para melhorar a legibilidade de cards, badges e faixa de cross-filter."""
    st.markdown(
        """
        <style>
        .block-container {
            padding-top: 1.4rem;
            padding-bottom: 2rem;
        }
        div[data-testid="stMetric"] {
            background-color: rgba(148, 163, 184, 0.08);
            border: 1px solid rgba(148, 163, 184, 0.22);
            border-radius: 12px;
            padding: 12px 16px;
        }
        .badge-mode {
            display: inline-block;
            padding: 4px 10px;
            border-radius: 999px;
            font-size: 0.80rem;
            font-weight: 600;
            margin-bottom: 0.4rem;
        }
        .badge-gemini {
            background-color: rgba(16, 185, 129, 0.16);
            color: #059669;
            border: 1px solid rgba(16, 185, 129, 0.35);
        }
        .badge-mock {
            background-color: rgba(245, 158, 11, 0.16);
            color: #D97706;
            border: 1px solid rgba(245, 158, 11, 0.35);
        }
        .cf-chip {
            display: inline-block;
            padding: 3px 10px;
            margin: 2px 6px 2px 0;
            border-radius: 999px;
            font-size: 0.82rem;
            font-weight: 600;
            background-color: rgba(37, 99, 235, 0.18);
            color: #93C5FD;
            border: 1px solid rgba(59, 130, 246, 0.45);
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _para_set_int(valor: Any) -> set[int]:
    if valor is None:
        return set()
    if isinstance(valor, (list, tuple, set)):
        return {int(v) for v in valor if v is not None}
    return {int(valor)}


def _para_set_str(valor: Any) -> set[str]:
    if valor is None:
        return set()
    if isinstance(valor, (list, tuple, set)):
        return {str(v) for v in valor if v is not None}
    return {str(valor)}


def grafico_barras_saude(
    distribuicao_valor: Dict[str, float],
    distribuicao_pct: Dict[str, float],
    titulo: str,
    media: Optional[float],
    niveis_selecionados: Any = None,
) -> go.Figure:
    """Cria barras horizontais clicáveis (ordem fixa 1 -> 2 -> 3) para Saúde Financeira ou Biológica.

    Usa um único trace `go.Bar` com `customdata`, `selectedpoints` sincronizado e
    `selected`/`unselected` explícitos para seleção/desseleção confiável no Streamlit.
    """
    selecionados_set = _para_set_int(niveis_selecionados)
    labels_ordem = list(distribuicao_valor.keys())
    labels_plot = list(reversed(labels_ordem))

    values = [float(distribuicao_valor[lbl]) for lbl in labels_plot]
    pcts = [float(distribuicao_pct.get(lbl, 0.0)) for lbl in labels_plot]
    niveis = [NIVEL_POR_ROTULO.get(lbl, idx + 1) for idx, lbl in enumerate(labels_plot)]
    cores = [CORES_SAUDE.get(lbl, "#64748B") for lbl in labels_plot]
    textos = [f"{formatar_brl(v)} ({p:.1f}%)" for v, p in zip(values, pcts)]

    indices_sel = [idx for idx, n in enumerate(niveis) if n in selecionados_set] if selecionados_set else None

    if selecionados_set:
        opacidades = [1.0 if n in selecionados_set else 0.30 for n in niveis]
        larguras_borda = [2.5 if n in selecionados_set else 0.0 for n in niveis]
        cores_borda = ["#FFFFFF" if n in selecionados_set else "rgba(0,0,0,0)" for n in niveis]
    else:
        opacidades = [0.95 for _ in niveis]
        larguras_borda = [0.0 for _ in niveis]
        cores_borda = ["rgba(0,0,0,0)" for _ in niveis]

    max_val = max(values) if values else 0.0
    subtitulo = (
        f"Média ponderada: {media:.2f}/3,00 • Clique em uma barra para filtrar"
        if media is not None
        else "Sem itens aplicáveis neste filtro"
    )

    bar_kwargs: Dict[str, Any] = dict(
        x=values,
        y=labels_plot,
        orientation="h",
        customdata=[[n] for n in niveis],
        text=textos,
        textposition="outside",
        cliponaxis=False,
        marker=dict(
            color=cores,
            opacity=opacidades,
            line=dict(color=cores_borda, width=larguras_borda),
        ),
        selected=dict(
            marker=dict(opacity=1.0),
            textfont=dict(color="#F8FAFC"),
        ),
        unselected=dict(
            marker=dict(opacity=0.32),
            textfont=dict(color="rgba(148, 163, 184, 0.65)"),
        ),
        hovertemplate="<b>%{y}</b><br>Gasto: R$ %{x:,.2f}<br>Clique para selecionar/desmarcar<extra></extra>",
    )
    if indices_sel:
        bar_kwargs["selectedpoints"] = indices_sel

    fig = go.Figure(data=[go.Bar(**bar_kwargs)])
    fig.update_layout(
        title=dict(
            text=f"{titulo}<br><sup style='color:#94A3B8'>{subtitulo}</sup>",
            x=0.0,
            font=dict(size=15),
        ),
        height=310,
        margin=dict(t=64, b=24, l=10, r=115),
        xaxis=dict(
            title="Gasto (R$)",
            range=[0, max_val * 1.32] if max_val > 0 else [0, 10],
        ),
        yaxis=dict(
            title="",
            categoryorder="array",
            categoryarray=labels_plot,
        ),
        showlegend=False,
        clickmode="event+select",
    )
    return fig


def grafico_barras_horizontais(
    dados: Dict[str, float],
    titulo: str,
    cor_principal: str = "#2563EB",
    top_n: int = 10,
    selecionados: Any = None,
) -> go.Figure:
    """Cria gráfico de barras horizontais clicável ordenado por valor em R$."""
    selecionados_set = _para_set_str(selecionados)
    pares = list(dados.items())[:top_n]
    if not pares:
        fig = go.Figure()
        fig.update_layout(
            title=dict(
                text=f"{titulo}<br><sup style='color:#94A3B8'>Sem dados para esta combinação de filtros</sup>",
                x=0.0,
                font=dict(size=15),
            ),
            height=340,
        )
        return fig

    df = pd.DataFrame(pares, columns=["Categoria", "Valor"]).sort_values("Valor", ascending=True)
    categorias = df["Categoria"].tolist()
    valores = df["Valor"].tolist()
    indices_sel = [idx for idx, c in enumerate(categorias) if c in selecionados_set] if selecionados_set else None

    if selecionados_set:
        opacidades = [1.0 if c in selecionados_set else 0.30 for c in categorias]
        larguras_borda = [2.5 if c in selecionados_set else 0.0 for c in categorias]
        cores_borda = ["#FFFFFF" if c in selecionados_set else "rgba(0,0,0,0)" for c in categorias]
    else:
        opacidades = [0.92 for _ in categorias]
        larguras_borda = [0.0 for _ in categorias]
        cores_borda = ["rgba(0,0,0,0)" for _ in categorias]

    max_val = max(valores) if valores else 0.0

    bar_kwargs: Dict[str, Any] = dict(
        x=valores,
        y=categorias,
        orientation="h",
        text=[formatar_brl(v) for v in valores],
        textposition="outside",
        cliponaxis=False,
        marker=dict(
            color=cor_principal,
            opacity=opacidades,
            line=dict(color=cores_borda, width=larguras_borda),
        ),
        selected=dict(
            marker=dict(opacity=1.0),
            textfont=dict(color="#F8FAFC"),
        ),
        unselected=dict(
            marker=dict(opacity=0.32),
            textfont=dict(color="rgba(148, 163, 184, 0.65)"),
        ),
        hovertemplate="<b>%{y}</b><br>Gasto: R$ %{x:,.2f}<br>Clique para selecionar/desmarcar<extra></extra>",
    )
    if indices_sel:
        bar_kwargs["selectedpoints"] = indices_sel

    fig = go.Figure(data=[go.Bar(**bar_kwargs)])
    fig.update_layout(
        title=dict(
            text=f"{titulo}<br><sup style='color:#94A3B8'>Clique em uma barra para filtrar</sup>",
            x=0.0,
            font=dict(size=15),
        ),
        height=350,
        margin=dict(t=64, b=24, l=10, r=85),
        xaxis=dict(
            title="Gasto (R$)",
            range=[0, max_val * 1.25] if max_val > 0 else [0, 10],
        ),
        yaxis=dict(
            title="",
            categoryorder="array",
            categoryarray=categorias,
        ),
        showlegend=False,
        clickmode="event+select",
    )
    return fig


def grafico_evolucao_temporal(
    evolucao: Sequence[Dict[str, Any]],
    datas_selecionadas: Any = None,
) -> go.Figure:
    """Plota evolução temporal clicável (barras de gasto + linhas de score Financeiro/Biológico)."""
    df = pd.DataFrame(evolucao)
    selecionadas_set = _para_set_str(datas_selecionadas)
    datas = df["data_compra"].tolist()
    indices_sel = [idx for idx, d in enumerate(datas) if d in selecionadas_set] if selecionadas_set else None

    if selecionadas_set:
        cores_barras = [
            "rgba(37, 99, 235, 0.88)" if d in selecionadas_set else "rgba(37, 99, 235, 0.22)"
            for d in datas
        ]
        larguras_borda = [2.5 if d in selecionadas_set else 0.0 for d in datas]
        cores_borda = ["#FFFFFF" if d in selecionadas_set else "rgba(0,0,0,0)" for d in datas]
    else:
        cores_barras = ["rgba(37, 99, 235, 0.45)" for _ in datas]
        larguras_borda = [0.0 for _ in datas]
        cores_borda = ["rgba(0,0,0,0)" for _ in datas]

    bar_kwargs: Dict[str, Any] = dict(
        x=datas,
        y=df["valor_total"],
        name="Gasto Total (R$)",
        marker=dict(
            color=cores_barras,
            line=dict(color=cores_borda, width=larguras_borda),
        ),
        selected=dict(
            marker=dict(opacity=1.0),
            textfont=dict(color="#F8FAFC"),
        ),
        unselected=dict(
            marker=dict(opacity=0.30),
            textfont=dict(color="rgba(148, 163, 184, 0.65)"),
        ),
        yaxis="y1",
        hovertemplate="Data: %{x}<br>Total: R$ %{y:,.2f}<br>Clique para filtrar esta data<extra></extra>",
    )
    if indices_sel:
        bar_kwargs["selectedpoints"] = indices_sel

    fig = go.Figure()
    fig.add_trace(go.Bar(**bar_kwargs))
    fig.add_trace(
        go.Scatter(
            x=datas,
            y=df["score_financeiro"],
            name="Score Financeiro (0-100)",
            mode="lines+markers",
            line=dict(color="#10B981", width=3),
            marker=dict(size=9),
            yaxis="y2",
            hovertemplate="Data: %{x}<br>Score Financeiro: %{y:.1f}/100<extra></extra>",
        )
    )
    if df["score_biologico"].notna().any():
        fig.add_trace(
            go.Scatter(
                x=datas,
                y=df["score_biologico"],
                name="Score Biológico (0-100)",
                mode="lines+markers",
                line=dict(color="#F59E0B", width=3, dash="dot"),
                marker=dict(size=9),
                yaxis="y2",
                connectgaps=True,
                hovertemplate="Data: %{x}<br>Score Biológico: %{y:.1f}/100<extra></extra>",
            )
        )

    fig.update_layout(
        title=dict(
            text="Evolução Temporal — Gastos vs. Scores de Saúde (0 a 100)<br>"
            "<sup style='color:#94A3B8'>Clique em uma data/barra para filtrar o dashboard</sup>",
            x=0.0,
            font=dict(size=15),
        ),
        height=370,
        margin=dict(t=72, b=30, l=10, r=10),
        xaxis=dict(type="category"),
        yaxis=dict(title="Gasto (R$)", side="left"),
        yaxis2=dict(title="Score (0–100)", side="right", overlaying="y", range=[0, 105]),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1.0),
        clickmode="event+select",
    )
    return fig


def grafico_cache_por_nota(metricas_ia: Sequence[Dict[str, Any]]) -> Optional[go.Figure]:
    """Mostra a evolução de Cache Hits vs. Itens Inéditos enviados à LLM em cada nota importada."""
    fase1 = [m for m in reversed(metricas_ia) if m.get("fase") == "categorizacao_lote"]
    if not fase1:
        return None

    indices = [f"Import #{idx + 1}" for idx in range(len(fase1))]
    hits = [int(m.get("cache_hits") or 0) for m in fase1]
    llm = [int(m.get("itens_enviados_llm") or 0) for m in fase1]

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            name="Cache Hits (0 tokens)",
            x=indices,
            y=hits,
            marker_color="#10B981",
        )
    )
    fig.add_trace(
        go.Bar(
            name="Inéditos (Batch LLM)",
            x=indices,
            y=llm,
            marker_color="#3B82F6",
        )
    )
    fig.update_layout(
        barmode="stack",
        title="Eficiência do Cache por Nota Importada",
        xaxis_title="Ordem de Importação",
        yaxis_title="Quantidade de Itens",
        height=320,
        margin=dict(t=50, b=30, l=10, r=10),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1.0),
    )
    return fig


def renderizar_diagnostico_deterministico(
    destaques_positivos: Sequence[Any],
    alertas: Sequence[Any],
) -> None:
    """Renderiza em duas colunas os acertos (verde) e pontos de atenção (amarelo/vermelho)."""
    col_ok, col_warn = st.columns(2)

    with col_ok:
        st.markdown("**✅ Onde Você Acertou**")
        if not destaques_positivos:
            st.info("Ainda não houve metas positivas atingidas neste recorte (ex.: Essenciais ≥ 60% ou Benéficos ≥ 50%).")
        else:
            for d in destaques_positivos:
                st.success(f"**{d.titulo}** — {d.descricao}")

    with col_warn:
        st.markdown("**⚠️ Pontos de Atenção**")
        if not alertas:
            st.success("Nenhuma anomalia financeira ou nutricional crítica foi detectada neste recorte.")
        else:
            for alerta in alertas:
                if alerta.severidade == "critico":
                    st.error(f"**{alerta.titulo}** — {alerta.descricao}")
                elif alerta.severidade == "atencao":
                    st.warning(f"**{alerta.titulo}** — {alerta.descricao}")
                else:
                    st.info(f"**{alerta.titulo}** — {alerta.descricao}")


def renderizar_tabela_ranking(
    itens_ranking: Sequence[Any],
    *,
    mensagem_vazio: str,
) -> None:
    """Renderiza tabela compacta de ranking com 'Gasto (R$)' formatado no padrão brasileiro."""
    if not itens_ranking:
        st.caption(mensagem_vazio)
        return

    linhas = [
        {
            "Produto": item.nome_limpo,
            "Subcategoria": item.subcategoria,
            "Gasto (R$)": formatar_brl(float(item.valor_total)),
        }
        for item in itens_ranking
    ]
    st.dataframe(pd.DataFrame(linhas), width="stretch", hide_index=True)
