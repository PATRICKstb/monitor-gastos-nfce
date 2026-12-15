"""Schemas Pydantic para ingestão, saída estruturada da IA (Fases 1 e 2) e agregados."""

from __future__ import annotations

import unicodedata
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

_MAPA_CATEGORIA_MACRO = {
    "alimentacao": "Alimentação",
    "farmacia": "Farmácia",
    "higiene & limpeza": "Higiene & Limpeza",
    "higiene e limpeza": "Higiene & Limpeza",
    "lazer": "Lazer",
    "casa": "Casa",
    "eletronicos": "Eletrônicos",
    "outros": "Outros",
}

CategoriaMacro = Literal[
    "Alimentação",
    "Farmácia",
    "Higiene & Limpeza",
    "Lazer",
    "Casa",
    "Eletrônicos",
    "Outros",
]

CategoriaEstabelecimento = Literal[
    "Mercado",
    "Farmácia",
    "Lazer",
    "Casa & Eletrônicos",
    "Outros",
]

OrigemNota = Literal["qr_code", "url", "arquivo_html", "arquivo_xml", "exemplo"]
OrigemClassificacao = Literal["cache", "gemini", "mock"]
NotaSaude = Literal[1, 2, 3]


class ItemExtraido(BaseModel):
    """Item bruto extraído de um cupom fiscal (NFC-e)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    descricao_bruta: str = Field(..., min_length=1, description="Descrição original conforme aparece no cupom fiscal.")
    quantidade: float = Field(default=1.0, gt=0, description="Quantidade comprada.")
    unidade: str = Field(default="UN", min_length=1, description="Unidade de medida (UN, KG, L, CX, etc.).")
    valor_unitario: float = Field(default=0.0, ge=0, description="Preço unitário em reais (R$).")
    valor_total: float = Field(..., ge=0, description="Valor total pago pelo item em reais (R$).")


class NotaExtraida(BaseModel):
    """Cabeçalho e itens brutos de uma NFC-e pronta para processamento."""

    model_config = ConfigDict(str_strip_whitespace=True)

    chave_acesso: Optional[str] = Field(default=None, description="Chave de acesso de 44 dígitos da NFC-e, quando disponível.")
    url_origem: Optional[str] = Field(default=None, description="URL da consulta SEFAZ-RS ou identificador da fonte.")
    estabelecimento: str = Field(..., min_length=1, description="Nome do estabelecimento emissor.")
    categoria_estabelecimento: CategoriaEstabelecimento = Field(
        default="Mercado",
        description="Perfil principal do estabelecimento para recorte imediato (Mercado vs. outros).",
    )
    data_compra: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$", description="Data da compra no formato ISO YYYY-MM-DD.")
    valor_total: float = Field(..., ge=0, description="Valor total da nota fiscal em reais (R$).")
    origem: OrigemNota = Field(default="exemplo", description="Canal de entrada da nota (qr_code, url ou exemplo).")
    itens: List[ItemExtraido] = Field(..., min_length=1, description="Lista de itens da nota fiscal.")


class ItemCategorizado(BaseModel):
    """Classificação estruturada retornada pela Fase 1 da IA (ou cache local)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    item_id: Optional[int] = Field(
        default=None,
        description="ID numérico exato do item recebido na entrada do lote, usado para pareamento seguro.",
    )
    descricao_original: str = Field(
        ...,
        min_length=1,
        description="Descrição bruta recebida na entrada do lote.",
    )
    nome_limpo: str = Field(
        ...,
        min_length=1,
        description="Nome legível normalizado a partir da sigla do cupom (ex: 'ARR T1 5KG' -> 'Arroz Tipo 1 5kg').",
    )
    categoria_macro: CategoriaMacro = Field(
        ...,
        description="Categoria macro do gasto.",
    )
    subcategoria: str = Field(
        ...,
        min_length=1,
        description="Subcategoria específica (ex: Hortifrúti, Grãos Básicos, Ultraprocessados, Medicamentos).",
    )
    saude_financeira: NotaSaude = Field(
        ...,
        description="1 = Essencial/bom custo-benefício, 2 = Questionável/conveniência, 3 = Supérfluo.",
    )
    saude_biologica: Optional[NotaSaude] = Field(
        default=None,
        description=(
            "1 = Benéfico/saudável/preventivo, 2 = Neutro/moderado, 3 = Prejudicial/ultraprocessado, "
            "null = Não se aplica (itens não biológicos/não ingeríveis como cabo USB, lâmpada, limpeza)."
        ),
    )

    @field_validator("categoria_macro", mode="before")
    @classmethod
    def _normalizar_categoria_macro(cls, value: object) -> object:
        if isinstance(value, str):
            sem_acento = "".join(
                ch for ch in unicodedata.normalize("NFKD", value.strip()) if not unicodedata.combining(ch)
            ).lower()
            if sem_acento in _MAPA_CATEGORIA_MACRO:
                return _MAPA_CATEGORIA_MACRO[sem_acento]
        return value

    @field_validator("saude_financeira", mode="before")
    @classmethod
    def _normalizar_saude_financeira(cls, value: object) -> object:
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
        return value

    @field_validator("saude_biologica", mode="before")
    @classmethod
    def _normalizar_na_biologico(cls, value: object) -> object:
        if value in ("", "N/A", "n/a", "null", "None"):
            return None
        if isinstance(value, str) and value.strip().isdigit():
            return int(value.strip())
        return value


class LoteCategorizacaoResponse(BaseModel):
    """Schema de resposta em lote (batching) da Fase 1 da IA."""

    itens: List[ItemCategorizado] = Field(
        ...,
        description="Lista completa com a categorização de cada item inédito enviado no lote.",
    )


class AlertaAnomalia(BaseModel):
    """Alerta determinístico detectado por regras Python/SQL (zero tokens)."""

    tipo: str = Field(..., description="Código identificador da regra de anomalia.")
    severidade: Literal["info", "atencao", "critico"] = Field(..., description="Nível de severidade do alerta.")
    titulo: str = Field(..., description="Título curto do alerta.")
    descricao: str = Field(..., description="Explicação objetiva baseada nos números calculados.")
    valor_envolvido: Optional[float] = Field(default=None, description="Montante financeiro relacionado ao alerta (R$).")


class DestaquePositivo(BaseModel):
    """Acerto determinístico detectado por regras positivas Python/SQL (zero tokens)."""

    tipo: str = Field(..., description="Código identificador da regra positiva.")
    eixo: Literal["financeiro", "biologico"] = Field(..., description="Eixo avaliado (financeiro ou biologico).")
    titulo: str = Field(..., description="Título curto do destaque positivo.")
    descricao: str = Field(..., description="Explicação objetiva baseada nos números calculados.")
    valor_envolvido: Optional[float] = Field(default=None, description="Montante financeiro relacionado ao destaque (R$).")


class ItemOfensor(BaseModel):
    """Item com impacto relevante nos índices financeiro ou biológico."""

    nome_limpo: str
    categoria_macro: str
    subcategoria: str
    valor_total: float
    saude_financeira: int
    saude_biologica: Optional[int] = None


class ResumoAgregadoIA(BaseModel):
    """JSON compacto agregado enviado à Fase 2 da IA (sem listas brutas de itens)."""

    recorte: str = Field(..., description="Recorte analisado (ex: 'Mercado (Financeiro + Nutricional)' ou 'Geral').")
    periodo: str = Field(..., description="Intervalo de datas coberto pela análise.")
    total_gasto: float = Field(..., ge=0)
    total_notas: int = Field(..., ge=0)
    total_itens: int = Field(..., ge=0)
    gastos_por_categoria: Dict[str, float] = Field(default_factory=dict)
    percentual_por_categoria: Dict[str, float] = Field(default_factory=dict)
    gastos_por_subcategoria_top: Dict[str, float] = Field(default_factory=dict)
    distribuicao_financeira_pct: Dict[str, float] = Field(default_factory=dict)
    distribuicao_biologica_pct: Dict[str, float] = Field(default_factory=dict)
    media_saude_financeira: float = Field(..., ge=0)
    media_saude_biologica: Optional[float] = Field(default=None)
    itens_biologia_na: int = Field(default=0, ge=0)
    alertas_anomalias: List[str] = Field(default_factory=list)
    top_ofensores_financeiros: List[ItemOfensor] = Field(default_factory=list)
    top_ofensores_biologicos: List[ItemOfensor] = Field(default_factory=list)


class ParecerAnaliticoIA(BaseModel):
    """Parecer estruturado retornado pela Fase 2 da IA sobre o JSON agregado."""

    resumo_executivo: str = Field(..., min_length=1, description="Síntese direta do cenário geral das compras.")
    saude_financeira: str = Field(
        ...,
        min_length=1,
        description="Análise prática da saúde financeira com foco em economia e priorização.",
    )
    saude_biologica: str = Field(
        ...,
        min_length=1,
        description="Análise prática da saúde biológica/nutricional considerando apenas itens aplicáveis.",
    )
    acoes_praticas: List[str] = Field(
        ...,
        min_length=1,
        description="Lista objetiva de 3 a 5 ações práticas para a próxima compra.",
    )
    alertas_destaque: List[str] = Field(
        default_factory=list,
        description="Principais pontos de atenção priorizados a partir das anomalias detectadas.",
    )
