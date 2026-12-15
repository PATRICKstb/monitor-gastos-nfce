"""Fase 2 da arquitetura de IA: geração de parecer analítico exclusivamente sobre JSON agregado."""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Sequence, Tuple

from src.ai.gemini_client import (
    criar_cliente_gemini,
    executar_interacao_com_resiliencia,
    extrair_json_resposta,
)
from src.config import (
    DEFAULT_GEMINI_FALLBACK_MODELS,
    DEFAULT_GEMINI_MODEL,
    GEMINI_BACKOFF_SECONDS,
    GEMINI_MAX_MODELS,
    GEMINI_MAX_RETRIES,
)
from src.database.db import DatabaseManager
from src.models.schemas import ParecerAnaliticoIA, ResumoAgregadoIA

SYSTEM_PROMPT_FASE2 = """
Você é um consultor sênior de finanças pessoais e saúde nutricional.
Você receberá APENAS um JSON compacto agregado já calculado por uma camada determinística.
REGRAS IMPORTANTES:
1. NÃO recalcule nem invente números diferentes dos presentes no JSON recebido.
2. Escreva em português do Brasil claro, direto, empático e acionável (sem jargões excessivos).
3. Divida o diagnóstico de forma equilibrada entre:
   - `saude_financeira`: onde o dinheiro está vazando, impacto de supérfluos/delivery e como economizar.
   - `saude_biologica`: qualidade nutricional das compras (lembrando que itens N/A já foram corretamente excluídos).
4. Em `acoes_praticas`, proponha de 3 a 5 ações específicas e mensuráveis para as próximas compras,
   citando os principais ofensores quando existirem.
""".strip()


def gerar_parecer_mock(resumo: ResumoAgregadoIA) -> ParecerAnaliticoIA:
    """Gera um parecer analítico estruturado e aderente aos dados reais sem consumir tokens da API."""
    cat_principal = next(iter(resumo.gastos_por_categoria.items()), ("Geral", 0.0))
    pct_fin_1 = resumo.distribuicao_financeira_pct.get("1 - Essencial", 0.0)
    pct_fin_3 = resumo.distribuicao_financeira_pct.get("3 - Supérfluo", 0.0)
    pct_bio_1 = resumo.distribuicao_biologica_pct.get("1 - Benéfico", 0.0)
    pct_bio_3 = resumo.distribuicao_biologica_pct.get("3 - Prejudicial", 0.0)

    resumo_exec = (
        f"No recorte '{resumo.recorte}' ({resumo.periodo}), foram registrados R$ {resumo.total_gasto:.2f} "
        f"em {resumo.total_notas} nota(s) ({resumo.total_itens} itens). A categoria líder foi "
        f"{cat_principal[0]} (R$ {cat_principal[1]:.2f}). A média de Saúde Financeira ficou em "
        f"{resumo.media_saude_financeira:.2f}/3,00"
        + (
            f" e a de Saúde Biológica em {resumo.media_saude_biologica:.2f}/3,00 "
            f"({resumo.itens_biologia_na} item(ns) N/A desconsiderado(s) do cálculo)."
            if resumo.media_saude_biologica is not None
            else " (sem itens com impacto biológico direto neste recorte)."
        )
    )

    nomes_fin = ", ".join(f"{o.nome_limpo} (R$ {o.valor_total:.2f})" for o in resumo.top_ofensores_financeiros[:3])
    saude_fin = (
        f"Os itens essenciais representam {pct_fin_1:.1f}% dos gastos, enquanto os supérfluos (Nível 3) "
        f"correspondem a {pct_fin_3:.1f}%. "
        + (
            f"Os maiores vilões financeiros do período foram: {nomes_fin}. "
            "Reduzir esses itens pela metade já gera alívio imediato no orçamento."
            if nomes_fin
            else "Não houve concentração relevante em itens supérfluos — ótimo controle de orçamento!"
        )
    )

    if resumo.media_saude_biologica is None:
        saude_bio = (
            "Neste filtro atual há apenas itens classificados como N/A para saúde biológica "
            "(como eletrônicos, casa ou limpeza), portanto nenhuma nota nutricional foi distorcida."
        )
    else:
        nomes_bio = ", ".join(f"{o.nome_limpo} (R$ {o.valor_total:.2f})" for o in resumo.top_ofensores_biologicos[:3])
        saude_bio = (
            f"Entre os itens com impacto biológico, {pct_bio_1:.1f}% são benéficos/in natura e "
            f"{pct_bio_3:.1f}% são prejudiciais/ultraprocessados. "
            + (
                f"Os principais ofensores nutricionais foram: {nomes_bio}. "
                "Substituir bebidas açucaradas, salgadinhos e prontos congelados por opções in natura "
                "melhorará diretamente a qualidade nutricional da rotina."
                if nomes_bio
                else "Excelente perfil nutricional, com predominância de alimentos minimamente processados."
            )
        )

    acoes: List[str] = []
    if resumo.top_ofensores_financeiros:
        top1 = resumo.top_ofensores_financeiros[0]
        acoes.append(
            f"Definir um teto mensal para '{top1.subcategoria}' e reduzir a compra de '{top1.nome_limpo}' "
            f"(impacto atual de R$ {top1.valor_total:.2f})."
        )
    if pct_bio_3 >= 20.0:
        acoes.append(
            "Ir ao mercado com lista fechada focada em hortifrúti, grãos e proteínas limpas, "
            "limitando ultraprocessados a no máximo 15% do valor da compra."
        )
    if any("Alta de preço" in a for a in resumo.alertas_anomalias):
        acoes.append(
            "Comparar o preço unitário dos itens com alerta de alta entre atacarejo e supermercado de bairro antes de repor."
        )
    acoes.append(
        "Manter a compra recorrente de itens básicos (arroz, feijão, ovos, hortifrúti) em estabelecimentos de menor preço unitário."
    )
    if len(acoes) < 3:
        acoes.append(
            "Revisar semanalmente o painel de Saúde Financeira vs. Biológica após cada nova NFC-e importada."
        )

    return ParecerAnaliticoIA(
        resumo_executivo=resumo_exec,
        saude_financeira=saude_fin,
        saude_biologica=saude_bio,
        acoes_praticas=acoes[:5],
        alertas_destaque=resumo.alertas_anomalias[:4],
    )


class GeradorParecerAnalitico:
    """Executa a Fase 2 da IA enviando apenas o JSON compacto agregado com retry e fallback."""

    def __init__(
        self,
        db: DatabaseManager,
        api_key: str = "",
        model: str = DEFAULT_GEMINI_MODEL,
        fallback_models: Sequence[str] = DEFAULT_GEMINI_FALLBACK_MODELS,
        usar_mock: bool = False,
        genai_client: Any = None,
        max_retries: int = GEMINI_MAX_RETRIES,
        max_models: int = GEMINI_MAX_MODELS,
        base_delay_seconds: float = GEMINI_BACKOFF_SECONDS,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.db = db
        self.api_key = (api_key or "").strip()
        self.model = model or DEFAULT_GEMINI_MODEL
        self.fallback_models = tuple(fallback_models)
        self.usar_mock = usar_mock or (not self.api_key and genai_client is None)
        self._client = genai_client
        self.max_retries = max_retries
        self.max_models = max_models
        self.base_delay_seconds = base_delay_seconds
        self._sleep_fn = sleep_fn

    def _obter_cliente_gemini(self) -> Any:
        if self._client is None:
            self._client = criar_cliente_gemini(self.api_key)
        return self._client

    def gerar_parecer(self, resumo: ResumoAgregadoIA) -> Tuple[ParecerAnaliticoIA, Dict[str, Any]]:
        """Gera, valida e persiste o parecer analítico da Fase 2 sobre o resumo agregado."""
        resumo_json = resumo.model_dump_json(indent=2)
        tokens_in = 0
        tokens_out = 0
        tokens_totais = 0
        usou_fallback = False

        if self.usar_mock:
            modo = "mock"
            modelo = "mock-analitico"
            parecer = gerar_parecer_mock(resumo)
        else:
            modo = "gemini"
            client = self._obter_cliente_gemini()
            prompt = (
                "Analise o resumo agregado de compras abaixo e gere um parecer objetivo, prático e "
                "acionável dividido em Saúde Financeira e Saúde Biológica/Nutricional.\n\n"
                f"JSON agregado:\n{resumo_json}"
            )
            interaction, modelo = executar_interacao_com_resiliencia(
                client=client,
                modelo_principal=self.model,
                fallback_models=self.fallback_models,
                system_instruction=SYSTEM_PROMPT_FASE2,
                input_text=prompt,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": ParecerAnaliticoIA.model_json_schema(),
                },
                max_retries=self.max_retries,
                max_models=self.max_models,
                base_delay_seconds=self.base_delay_seconds,
                sleep_fn=self._sleep_fn,
            )
            usou_fallback = modelo != self.model

            parecer = ParecerAnaliticoIA.model_validate_json(extrair_json_resposta(interaction.output_text))
            usage = getattr(interaction, "usage", None)
            tokens_in = int(getattr(usage, "total_input_tokens", 0) or 0)
            tokens_out = int(getattr(usage, "total_output_tokens", 0) or 0)
            tokens_totais = int(getattr(usage, "total_tokens", 0) or (tokens_in + tokens_out))

        self.db.registrar_metrica_ia(
            nota_id=None,
            fase="feedback_analitico",
            modelo=modelo,
            modo=modo,
            itens_total=0,
            cache_hits=0,
            itens_enviados_llm=0,
            tokens_entrada=tokens_in,
            tokens_saida=tokens_out,
            tokens_totais=tokens_totais,
            tokens_economizados_estimados=0,
        )
        self.db.salvar_feedback_ia(
            recorte=resumo.recorte,
            modo=modo,
            modelo=modelo,
            resumo_json=resumo_json,
            parecer=parecer,
            tokens_totais=tokens_totais,
        )

        meta = {
            "modo": modo,
            "modelo": modelo,
            "usou_fallback": usou_fallback,
            "tokens_entrada": tokens_in,
            "tokens_saida": tokens_out,
            "tokens_totais": tokens_totais,
            "resumo_json": resumo_json,
        }
        return parecer, meta
