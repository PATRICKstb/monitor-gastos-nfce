"""Fase 1 da arquitetura de IA: cache local + categorização em lote (batching) com Gemini ou Mock."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from src.ai.gemini_client import (
    criar_cliente_gemini,
    executar_interacao_com_resiliencia,
    extrair_json_resposta,
)
from src.config import (
    DEFAULT_GEMINI_FALLBACK_MODELS,
    DEFAULT_GEMINI_MODEL,
    ESTIMATED_TOKENS_PER_CACHED_ITEM,
    GEMINI_BACKOFF_SECONDS,
    GEMINI_MAX_MODELS,
    GEMINI_MAX_RETRIES,
)
from src.database.db import DatabaseManager, normalizar_descricao
from src.models.schemas import (
    ItemCategorizado,
    LoteCategorizacaoResponse,
    NotaExtraida,
)

logger = logging.getLogger(__name__)

MAX_DESCRICAO_LLM_CHARS = 120

SYSTEM_PROMPT_FASE1 = """
Você é um especialista em finanças pessoais, nutrição clínica e leitura de cupons fiscais brasileiros (NFC-e).
Sua tarefa é normalizar e categorizar uma lista de itens de cupom fiscal identificados por `item_id` e `descricao`.

Regras estritas de classificação:
1. `item_id`: devolva EXATAMENTE o mesmo inteiro `item_id` recebido para cada item.
2. `descricao_original`: devolva a descrição recebida para aquele item.
3. `nome_limpo`: traduza siglas truncadas para português claro (ex: 'ARR T1 5KG TIO JOAO' -> 'Arroz Tipo 1 5kg').
4. `categoria_macro`: escolha estritamente uma entre:
   'Alimentação', 'Farmácia', 'Higiene & Limpeza', 'Lazer', 'Casa', 'Eletrônicos', 'Outros'.
5. `subcategoria`: seja objetivo e padronizado (ex: 'Hortifrúti', 'Grãos Básicos', 'Proteínas',
   'Laticínios', 'Gorduras Boas', 'Ultraprocessados', 'Bebidas Alcoólicas', 'Delivery/Prontos',
   'Medicamentos', 'Preventivo/Suplementos', 'Higiene Pessoal', 'Limpeza Doméstica',
   'Iluminação/Elétrica', 'Acessórios Tech', 'Outros').
6. `saude_financeira` (inteiro 1, 2 ou 3):
   - 1 = Essencial / bom custo-benefício (alimentos básicos, proteínas limpas, limpeza básica, medicamentos essenciais).
   - 2 = Questionável / conveniência / marca ou preço intermediário (prontos moderados, acessórios úteis não urgentes).
   - 3 = Supérfluo / desperdício / alto custo por impulso (refrigerantes, salgadinhos, doces, álcool, delivery caro).
7. `saude_biologica` (inteiro 1, 2, 3 ou null):
   - 1 = Benéfico / saudável / in natura / preventivo (frutas, legumes, grãos integrais, ovos, peito de frango, azeite, vitaminas, protetor solar).
   - 2 = Neutro / moderado (arroz branco, leite integral, pães simples, medicamentos sintomáticos).
   - 3 = Prejudicial / ultraprocessado / alto açúcar, sódio ou álcool (refrigerante, biscoito recheado, salgadinho, pizza congelada, cerveja, macarrão instantâneo, fast food).
   - null = NÃO SE APLICA! Use OBRIGATORIAMENTE null para qualquer item que não seja ingerível nem de saúde biológica direta
     (ex: cabo USB, lâmpada, extensão elétrica, detergente, sabão em pó, papel higiênico).
""".strip()


def higienizar_descricao_para_llm(texto: str, max_chars: int = MAX_DESCRICAO_LLM_CHARS) -> str:
    """Remove caracteres de controle/quebras de linha e trunca descrições muito longas da SEFAZ."""
    sem_controle = re.sub(r"[\x00-\x1f\x7f]+", " ", texto or "")
    limpo = re.sub(r"\s+", " ", sem_controle).strip()
    if len(limpo) > max_chars:
        limpo = limpo[:max_chars].rstrip()
    return limpo or "ITEM SEM DESCRICAO"


# Dicionário semântico de fallback/mock para siglas reais e demonstração offline fiel
_REGRAS_MOCK: List[Tuple[Tuple[str, ...], Dict[str, Any]]] = [
    # Eletrônicos & Casa (sempre saude_biologica = None!)
    (
        ("cabo usb", "carregador", "fone", "mouse", "teclado", "pendrive", "hdmi"),
        {
            "categoria_macro": "Eletrônicos",
            "subcategoria": "Acessórios Tech",
            "saude_financeira": 2,
            "saude_biologica": None,
        },
    ),
    (
        ("lampada", "lamp ", "extensao eletrica", "tomada", "pilha", "bateria", "vela", "vassoura", "balde", "pano"),
        {
            "categoria_macro": "Casa",
            "subcategoria": "Iluminação/Elétrica",
            "saude_financeira": 1,
            "saude_biologica": None,
        },
    ),
    # Higiene & Limpeza (saude_biologica = None para não distorcer nutrição)
    (
        ("detergente", "sabao po", "sabao em po", "amaciante", "agua sanitaria", "desinfetante", "esponja", "papel hig"),
        {
            "categoria_macro": "Higiene & Limpeza",
            "subcategoria": "Limpeza Doméstica",
            "saude_financeira": 1,
            "saude_biologica": None,
        },
    ),
    (
        ("creme dental", "pasta dente", "sabonete", "shampoo", "desodorante", "escova dental", "fio dental"),
        {
            "categoria_macro": "Higiene & Limpeza",
            "subcategoria": "Higiene Pessoal",
            "saude_financeira": 1,
            "saude_biologica": None,
        },
    ),
    # Farmácia (preventivos = 1, medicamentos comuns = 2)
    (
        ("vitamina", "omega 3", "protetor solar", "filtro solar", "colageno"),
        {
            "categoria_macro": "Farmácia",
            "subcategoria": "Preventivo/Suplementos",
            "saude_financeira": 1,
            "saude_biologica": 1,
        },
    ),
    (
        ("dipirona", "paracetamol", "ibuprofeno", "omeprazol", "losartana", "amoxicilina", "antialerg", "xarope"),
        {
            "categoria_macro": "Farmácia",
            "subcategoria": "Medicamentos",
            "saude_financeira": 1,
            "saude_biologica": 2,
        },
    ),
    # Lazer / Delivery / Bebidas alcoólicas
    (
        ("delivery", "ifood", "combo pizza", "hamburguer", "burger", "brownie delivery", "sushi delivery"),
        {
            "categoria_macro": "Lazer",
            "subcategoria": "Delivery/Prontos",
            "saude_financeira": 3,
            "saude_biologica": 3,
        },
    ),
    (
        ("cerveja", "vinho", "vodka", "whisky", "gin ", "espumante", "chopp"),
        {
            "categoria_macro": "Lazer",
            "subcategoria": "Bebidas Alcoólicas",
            "saude_financeira": 3,
            "saude_biologica": 3,
        },
    ),
    # Alimentação — Ultraprocessados
    (
        (
            "refrig",
            "coca",
            "guarana",
            "bisc rech",
            "biscoito rech",
            "bolacha rech",
            "salgadinho",
            "pizza congel",
            "lasanha congel",
            "macarrao instant",
            "miojo",
            "nuggets",
            "salsicha",
            "presunto",
            "mortadela",
            "achocolatado",
            "sorvete",
            "chocolate",
            "energetico",
        ),
        {
            "categoria_macro": "Alimentação",
            "subcategoria": "Ultraprocessados",
            "saude_financeira": 3,
            "saude_biologica": 3,
        },
    ),
    # Alimentação — Hortifrúti / Saudáveis
    (
        (
            "brocolis",
            "banana",
            "tomate",
            "maca",
            "alface",
            "cenoura",
            "batata",
            "cebola",
            "alho",
            "abacate",
            "laranja",
            "morango",
            "couve",
            "espinafre",
            "mamao",
            "uva",
        ),
        {
            "categoria_macro": "Alimentação",
            "subcategoria": "Hortifrúti",
            "saude_financeira": 1,
            "saude_biologica": 1,
        },
    ),
    (
        ("aveia", "quinoa", "chia", "linhaca", "feij", "lentilha", "grao de bico", "grao bico"),
        {
            "categoria_macro": "Alimentação",
            "subcategoria": "Grãos Básicos",
            "saude_financeira": 1,
            "saude_biologica": 1,
        },
    ),
    (
        ("peito frango", "frango", "ovo", "ovos", "salmao", "tilapia", "sardinha", "patinho", "carne moida"),
        {
            "categoria_macro": "Alimentação",
            "subcategoria": "Proteínas",
            "saude_financeira": 1,
            "saude_biologica": 1,
        },
    ),
    (
        ("azeite", "castanha", "nozes", "amendoim"),
        {
            "categoria_macro": "Alimentação",
            "subcategoria": "Gorduras Boas",
            "saude_financeira": 2,
            "saude_biologica": 1,
        },
    ),
    (
        ("iogurte natural", "kefir"),
        {
            "categoria_macro": "Alimentação",
            "subcategoria": "Laticínios",
            "saude_financeira": 1,
            "saude_biologica": 1,
        },
    ),
    # Alimentação — Neutros / Básicos
    (
        ("arr ", "arroz", "macarrao", "farinha", "pao ", "tapioca"),
        {
            "categoria_macro": "Alimentação",
            "subcategoria": "Grãos Básicos",
            "saude_financeira": 1,
            "saude_biologica": 2,
        },
    ),
    (
        ("leite", "queijo", "manteiga", "requeijao", "iogurte"),
        {
            "categoria_macro": "Alimentação",
            "subcategoria": "Laticínios",
            "saude_financeira": 1,
            "saude_biologica": 2,
        },
    ),
    (
        ("cafe", "cha ", "agua mineral"),
        {
            "categoria_macro": "Alimentação",
            "subcategoria": "Bebidas Básicas",
            "saude_financeira": 1,
            "saude_biologica": 1,
        },
    ),
]

_NOMES_LIMPOS_MAP: Dict[str, str] = {
    "arr t1 5kg tio joao": "Arroz Tipo 1 5kg (Tio João)",
    "feij preto 1kg namorado": "Feijão Preto 1kg",
    "peito frango sassami 1kg": "Peito de Frango Sassami 1kg",
    "ovos vermelhos dz": "Ovos Vermelhos (Dúzia)",
    "brocolis ninja un": "Brócolis Ninja (Unidade)",
    "banana prata kg": "Banana Prata (kg)",
    "tomate italiano kg": "Tomate Italiano (kg)",
    "azeite oliva ext virg 500ml": "Azeite de Oliva Extra Virgem 500ml",
    "leite integral uht 1l": "Leite Integral UHT 1L",
    "refrig cola 2l": "Refrigerante de Cola 2L",
    "bisc rech choc 140g": "Biscoito Recheado de Chocolate 140g",
    "detergente liq neutro 500ml": "Detergente Líquido Neutro 500ml",
    "aveia flocos finos 500g": "Aveia em Flocos Finos 500g",
    "iogurte natural int 170g": "Iogurte Natural Integral 170g",
    "sabao po roupas 1 6kg": "Sabão em Pó para Roupas 1,6kg",
    "papel hig folha dupla 12un": "Papel Higiênico Folha Dupla (12 un)",
    "salgadinho milho queijo 140g": "Salgadinho de Milho Sabor Queijo 140g",
    "pizza congelada calabresa 460g": "Pizza Congelada Calabresa 460g",
    "cerveja puro malte ln 6un": "Cerveja Puro Malte Long Neck (6 un)",
    "macarrao instantaneo 85g": "Macarrão Instantâneo 85g",
    "dipirona monoidratada 500mg 20cp": "Dipirona Monoidratada 500mg (20 cp)",
    "vitamina d3 2000ui 60caps": "Vitamina D3 2000UI (60 cáps)",
    "protetor solar fps 50 200ml": "Protetor Solar FPS 50 200ml",
    "creme dental fluor 90g": "Creme Dental com Flúor 90g",
    "sabonete barra hidratante 90g": "Sabonete em Barra Hidratante 90g",
    "cabo usb-c turbo 2m": "Cabo USB-C Turbo 2m",
    "lampada led 9w branca": "Lâmpada LED 9W Branca",
    "extensao eletrica 5 tomadas": "Extensão Elétrica 5 Tomadas",
    "combo pizza grande delivery": "Combo Pizza Grande (Delivery)",
    "sobremesa brownie delivery": "Sobremesa Brownie (Delivery)",
}


def _embelezar_sigla(descricao_bruta: str) -> str:
    norm = normalizar_descricao(descricao_bruta)
    if norm in _NOMES_LIMPOS_MAP:
        return _NOMES_LIMPOS_MAP[norm]

    substituicoes = {
        r"\bARR\b": "Arroz",
        r"\bFEIJ\b": "Feijão",
        r"\bREFRIG\b": "Refrigerante",
        r"\bBISC\b": "Biscoito",
        r"\bRECH\b": "Recheado",
        r"\bCHOC\b": "Chocolate",
        r"\bLIQ\b": "Líquido",
        r"\bINT\b": "Integral",
        r"\bDZ\b": "Dúzia",
        r"\bPCT\b": "Pacote",
        r"\bLAMP\b": "Lâmpada",
    }
    texto = descricao_bruta.strip()
    for padrao, troca in substituicoes.items():
        texto = re.sub(padrao, troca, texto, flags=re.IGNORECASE)
    return " ".join(p.capitalize() if len(p) > 2 else p.lower() for p in texto.split())


def categorizar_item_mock(descricao_bruta: str) -> ItemCategorizado:
    """Classifica um item via regras semânticas locais (Modo Demonstração / Fallback)."""
    norm = f" {normalizar_descricao(descricao_bruta)} "
    nome_limpo = _embelezar_sigla(descricao_bruta)

    for palavras_chave, perfil in _REGRAS_MOCK:
        if any(f" {kw}" in norm or kw in norm for kw in palavras_chave):
            return ItemCategorizado(
                descricao_original=descricao_bruta,
                nome_limpo=nome_limpo,
                categoria_macro=perfil["categoria_macro"],
                subcategoria=perfil["subcategoria"],
                saude_financeira=perfil["saude_financeira"],
                saude_biologica=perfil["saude_biologica"],
            )

    return ItemCategorizado(
        descricao_original=descricao_bruta,
        nome_limpo=nome_limpo,
        categoria_macro="Outros",
        subcategoria="Diversos",
        saude_financeira=2,
        saude_biologica=None,
    )


@dataclass(frozen=True)
class ResultadoIngestaoNota:
    """Resumo retornado após ingerir, categorizar e salvar uma nota fiscal."""

    nota_id: Optional[int]
    estabelecimento: str
    itens_total: int
    cache_hits: int
    itens_enviados_llm: int
    modo: str
    modelo: str
    tokens_entrada: int
    tokens_saida: int
    tokens_totais: int
    tokens_economizados_estimados: int
    duplicada: bool = False
    usou_fallback: bool = False
    mensagem: str = ""


class CategorizadorProdutos:
    """Orquestra a Fase 1: consulta ao cache local + batching único no Gemini (ou Mock)."""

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

    def _chamar_gemini_lote(
        self,
        itens_lote: Sequence[Tuple[int, str]],
    ) -> Tuple[List[ItemCategorizado], str, int, int, int]:
        """Envia TODOS os itens inéditos numerados por `item_id` em uma única requisição com retry e fallback."""
        client = self._obter_cliente_gemini()
        payload_lista = [
            {"item_id": item_id, "descricao": higienizar_descricao_para_llm(desc)}
            for item_id, desc in itens_lote
        ]
        payload_itens = json.dumps(payload_lista, ensure_ascii=False, indent=2)
        prompt = (
            "Categorize todos os itens de cupom fiscal listados abaixo em um único JSON "
            "seguindo estritamente o schema informado. Preserve o campo `item_id` de cada item.\n\n"
            f"Itens inéditos:\n{payload_itens}"
        )

        interaction, modelo_efetivo = executar_interacao_com_resiliencia(
            client=client,
            modelo_principal=self.model,
            fallback_models=self.fallback_models,
            system_instruction=SYSTEM_PROMPT_FASE1,
            input_text=prompt,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": LoteCategorizacaoResponse.model_json_schema(),
            },
            max_retries=self.max_retries,
            max_models=self.max_models,
            base_delay_seconds=self.base_delay_seconds,
            sleep_fn=self._sleep_fn,
        )

        json_limpo = extrair_json_resposta(interaction.output_text)
        resposta = LoteCategorizacaoResponse.model_validate_json(json_limpo)

        usage = getattr(interaction, "usage", None)
        tokens_in = int(getattr(usage, "total_input_tokens", 0) or 0)
        tokens_out = int(getattr(usage, "total_output_tokens", 0) or 0)
        tokens_totais = int(getattr(usage, "total_tokens", 0) or (tokens_in + tokens_out))
        return resposta.itens, modelo_efetivo, tokens_in, tokens_out, tokens_totais

    def processar_nota(self, nota: NotaExtraida) -> ResultadoIngestaoNota:
        """Executa o pipeline completo da Fase 1 para uma nota fiscal."""
        if nota.chave_acesso and self.db.nota_existe(nota.chave_acesso):
            return ResultadoIngestaoNota(
                nota_id=None,
                estabelecimento=nota.estabelecimento,
                itens_total=len(nota.itens),
                cache_hits=0,
                itens_enviados_llm=0,
                modo="cache",
                modelo=self.model,
                tokens_entrada=0,
                tokens_saida=0,
                tokens_totais=0,
                tokens_economizados_estimados=0,
                duplicada=True,
                mensagem=f"Nota de '{nota.estabelecimento}' ({nota.data_compra}) já existe no banco.",
            )

        descricoes_norm = [
            normalizar_descricao(item.descricao_bruta) or f"item_{idx + 1}"
            for idx, item in enumerate(nota.itens)
        ]
        encontrados_cache = self.db.buscar_cache(descricoes_norm)

        ineditos_por_norm: Dict[str, str] = {}
        hits_descricoes: List[str] = []

        for item, norm in zip(nota.itens, descricoes_norm):
            if norm in encontrados_cache:
                hits_descricoes.append(norm)
            elif norm not in ineditos_por_norm:
                ineditos_por_norm[norm] = item.descricao_bruta

        novas_classificacoes: Dict[str, ItemCategorizado] = {}
        tokens_in = 0
        tokens_out = 0
        tokens_totais = 0
        modo_usado = "cache"
        modelo_usado = "cache-local"

        usou_fallback = False

        if ineditos_por_norm:
            itens_numerados: List[Tuple[int, str, str]] = [
                (idx + 1, norm, desc_bruta)
                for idx, (norm, desc_bruta) in enumerate(ineditos_por_norm.items())
            ]
            if self.usar_mock:
                modo_usado = "mock"
                modelo_usado = "mock-semantico"
                categorizados = [
                    categorizar_item_mock(desc_bruta).model_copy(update={"item_id": item_id})
                    for item_id, _, desc_bruta in itens_numerados
                ]
            else:
                modo_usado = "gemini"
                categorizados, modelo_usado, tokens_in, tokens_out, tokens_totais = self._chamar_gemini_lote(
                    [(item_id, desc_bruta) for item_id, _, desc_bruta in itens_numerados]
                )
                usou_fallback = modelo_usado != self.model

            # Reconciliação tolerante: 1) por item_id, 2) por descrição normalizada, 3) por posição (se mesmo tamanho), 4) fallback mock
            mapa_por_id = {c.item_id: c for c in categorizados if c.item_id is not None}
            mapa_por_norm = {
                normalizar_descricao(c.descricao_original): c
                for c in categorizados
                if normalizar_descricao(c.descricao_original)
            }
            mesmo_tamanho = len(categorizados) == len(itens_numerados)

            entradas_cache: List[Tuple[str, str, ItemCategorizado]] = []
            for pos, (item_id, norm, desc_bruta) in enumerate(itens_numerados):
                cat = mapa_por_id.get(item_id)
                if cat is None:
                    cat = mapa_por_norm.get(norm)
                if cat is None:
                    cat = mapa_por_norm.get(normalizar_descricao(higienizar_descricao_para_llm(desc_bruta)))
                if cat is None and mesmo_tamanho:
                    cat = categorizados[pos]
                if cat is None:
                    logger.warning(
                        "Item inédito '%s' (id=%d) não encontrado na resposta do lote; usando fallback local.",
                        desc_bruta,
                        item_id,
                    )
                    cat = categorizar_item_mock(desc_bruta)
                novas_classificacoes[norm] = cat
                entradas_cache.append((norm, desc_bruta, cat))

            self.db.salvar_cache_lote(entradas_cache)

        if hits_descricoes:
            self.db.incrementar_cache_hits(hits_descricoes)

        # Monta lista final de itens prontos para persistência
        itens_para_salvar: List[Dict[str, Any]] = []
        vistos_nesta_nota: set[str] = set()
        cache_hits_efetivos = 0

        for item, norm in zip(nota.itens, descricoes_norm):
            if norm in encontrados_cache:
                dados_cat = encontrados_cache[norm]
                origem_cls = "cache"
                cache_hits_efetivos += 1
            else:
                cat_obj = novas_classificacoes[norm]
                dados_cat = {
                    "nome_limpo": cat_obj.nome_limpo,
                    "categoria_macro": cat_obj.categoria_macro,
                    "subcategoria": cat_obj.subcategoria,
                    "saude_financeira": int(cat_obj.saude_financeira),
                    "saude_biologica": int(cat_obj.saude_biologica) if cat_obj.saude_biologica is not None else None,
                }
                # Se um item inédito aparece repetido na mesma nota, a 2ª ocorrência aproveita o batch único
                origem_cls = "cache" if norm in vistos_nesta_nota else modo_usado
                if norm in vistos_nesta_nota:
                    cache_hits_efetivos += 1
                vistos_nesta_nota.add(norm)

            itens_para_salvar.append(
                {
                    "descricao_bruta": item.descricao_bruta,
                    "descricao_normalizada": norm,
                    "quantidade": item.quantidade,
                    "unidade": item.unidade,
                    "valor_unitario": item.valor_unitario,
                    "valor_total": item.valor_total,
                    "nome_limpo": dados_cat["nome_limpo"],
                    "categoria_macro": dados_cat["categoria_macro"],
                    "subcategoria": dados_cat["subcategoria"],
                    "saude_financeira": dados_cat["saude_financeira"],
                    "saude_biologica": dados_cat["saude_biologica"],
                    "origem_classificacao": origem_cls,
                }
            )

        nota_id = self.db.salvar_nota_e_itens(nota, itens_para_salvar)
        tokens_economizados = cache_hits_efetivos * ESTIMATED_TOKENS_PER_CACHED_ITEM

        self.db.registrar_metrica_ia(
            nota_id=nota_id,
            fase="categorizacao_lote",
            modelo=modelo_usado,
            modo=modo_usado,
            itens_total=len(nota.itens),
            cache_hits=cache_hits_efetivos,
            itens_enviados_llm=len(ineditos_por_norm),
            tokens_entrada=tokens_in,
            tokens_saida=tokens_out,
            tokens_totais=tokens_totais,
            tokens_economizados_estimados=tokens_economizados,
        )

        fallback_txt = f" via fallback `{modelo_usado}`" if usou_fallback else ""
        msg = (
            f"Nota de '{nota.estabelecimento}' salva ({len(nota.itens)} itens: "
            f"{cache_hits_efetivos} via cache, {len(ineditos_por_norm)} inéditos via {modo_usado}{fallback_txt})."
        )
        return ResultadoIngestaoNota(
            nota_id=nota_id,
            estabelecimento=nota.estabelecimento,
            itens_total=len(nota.itens),
            cache_hits=cache_hits_efetivos,
            itens_enviados_llm=len(ineditos_por_norm),
            modo=modo_usado,
            modelo=modelo_usado,
            tokens_entrada=tokens_in,
            tokens_saida=tokens_out,
            tokens_totais=tokens_totais,
            tokens_economizados_estimados=tokens_economizados,
            duplicada=False,
            usou_fallback=usou_fallback,
            mensagem=msg,
        )
