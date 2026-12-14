"""Componentes visuais e gráficos Plotly para o dashboard Streamlit."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

import pandas as pd
import plotly.express as px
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

CORES_CATEGORIA = [
    "#2563EB",
    "#10B981",
    "#F59E0B",
    "#8B5CF6",
    "#EC4899",
    "#14B8A6",
    "#64748B",
]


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
    """Injeta CSS sutil para melhorar a legibilidade de cards e badges no Streamlit."""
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
        </style>
        """,
        unsafe_allow_html=True,
    )


def grafico_rosca_saude(
    distribuicao_valor: Dict[str, float],
    titulo: str,
    subtitulo_centro: str,
) -> go.Figure:
    """Cria um gráfico de rosca Plotly para os níveis 1/2/3 de saúde financeira ou biológica."""
    labels = list(distribuicao_valor.keys())
    values = [float(v) for v in distribuicao_valor.values()]
    colors = [CORES_SAUDE.get(lbl, "#64748B") for lbl in labels]

    fig = go.Figure(
        data=[
            go.Pie(
                labels=labels,
                values=values,
                hole=0.58,
                sort=False,
                marker=dict(colors=colors, line=dict(color="rgba(255,255,255,0.6)", width=2)),
                textinfo="percent",
                hovertemplate="<b>%{label}</b><br>Valor: R$ %{value:,.2f}<br>Participação: %{percent}<extra></extra>",
            )
        ]
    )
    fig.update_layout(
        title=dict(text=titulo, x=0.0, font=dict(size=16)),
        height=330,
        margin=dict(t=50, b=20, l=10, r=10),
        legend=dict(orientation="h", yanchor="bottom", y=-0.16, xanchor="center", x=0.5),
        annotations=[
            dict(
                text=subtitulo_centro,
                x=0.5,
                y=0.5,
                font_size=14,
                showarrow=False,
            )
        ],
    )
    return fig


def grafico_barras_horizontais(
    dados: Dict[str, float],
    titulo: str,
    cor_principal: str = "#2563EB",
    top_n: int = 10,
) -> go.Figure:
    """Cria gráfico de barras horizontais ordenado por valor em R$."""
    pares = list(dados.items())[:top_n]
    df = pd.DataFrame(pares, columns=["Categoria", "Valor"])
    df = df.sort_values("Valor", ascending=True)

    fig = px.bar(
        df,
        x="Valor",
        y="Categoria",
        orientation="h",
        text=df["Valor"].apply(formatar_brl),
        title=titulo,
        color_discrete_sequence=[cor_principal],
    )
    fig.update_traces(textposition="outside", cliponaxis=False)
    fig.update_layout(
        height=350,
        margin=dict(t=50, b=20, l=10, r=60),
        xaxis_title="Gasto (R$)",
        yaxis_title="",
        showlegend=False,
    )
    return fig


def grafico_evolucao_temporal(evolucao: Sequence[Dict[str, Any]]) -> go.Figure:
    """Plota evolução de gastos (barras) e scores Financeiro/Biológico (linhas 0-100)."""
    df = pd.DataFrame(evolucao)

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=df["data_compra"],
            y=df["valor_total"],
            name="Gasto Total (R$)",
            marker_color="rgba(37, 99, 235, 0.35)",
            yaxis="y1",
            hovertemplate="Data: %{x}<br>Total: R$ %{y:,.2f}<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=df["data_compra"],
            y=df["score_financeiro"],
            name="Score Financeiro (0-100)",
            mode="lines+markers",
            line=dict(color="#10B981", width=3),
            yaxis="y2",
            hovertemplate="Data: %{x}<br>Score Financeiro: %{y:.1f}/100<extra></extra>",
        )
    )
    if df["score_biologico"].notna().any():
        fig.add_trace(
            go.Scatter(
                x=df["data_compra"],
                y=df["score_biologico"],
                name="Score Biológico (0-100)",
                mode="lines+markers",
                line=dict(color="#F59E0B", width=3, dash="dot"),
                yaxis="y2",
                connectgaps=True,
                hovertemplate="Data: %{x}<br>Score Biológico: %{y:.1f}/100<extra></extra>",
            )
        )

    fig.update_layout(
        title="Evolução Temporal — Gastos vs. Scores de Saúde (0 a 100)",
        height=360,
        margin=dict(t=50, b=30, l=10, r=10),
        yaxis=dict(title="Gasto (R$)", side="left"),
        yaxis2=dict(title="Score (0–100)", side="right", overlaying="y", range=[0, 105]),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1.0),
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


def renderizar_alertas(alertas: Sequence[Any]) -> None:
    """Renderiza cartões de alertas determinísticos conforme a severidade."""
    if not alertas:
        st.success("Nenhuma anomalia financeira ou nutricional crítica foi detectada neste recorte.")
        return

    for alerta in alertas:
        if alerta.severidade == "critico":
            st.error(f"**{alerta.titulo}** — {alerta.descricao}")
        elif alerta.severidade == "atencao":
            st.warning(f"**{alerta.titulo}** — {alerta.descricao}")
        else:
            st.info(f"**{alerta.titulo}** — {alerta.descricao}")
