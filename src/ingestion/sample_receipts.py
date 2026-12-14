"""Notas fiscais (NFC-e) realistas embutidas para testes e demonstração sem bloqueio da SEFAZ."""

from __future__ import annotations

from typing import Dict, List

from src.models.schemas import ItemExtraido, NotaExtraida


def obter_notas_exemplo() -> List[NotaExtraida]:
    """Retorna 5 NFC-e realistas (RS) cobrindo Mercado, Farmácia, Casa/Eletrônicos e Lazer.

    A Nota 2 e a Nota 3 repetem propositalmente diversas siglas da Nota 1 para demonstrar
    de forma transparente o funcionamento e a economia de tokens da tabela `cache_produtos`.
    A Nota 5 inclui itens não biológicos (cabo USB, lâmpada LED) para demonstrar `saude_biologica = null`.
    """
    return [
        NotaExtraida(
            chave_acesso="43261193015006000113650010001045211000452110",
            url_origem="exemplo://zaffari-mercado-semana-1",
            estabelecimento="COMPANHIA ZAFFARI COMERCIO E INDUSTRIA",
            categoria_estabelecimento="Mercado",
            data_compra="2026-11-18",
            valor_total=216.65,
            origem="exemplo",
            itens=[
                ItemExtraido(descricao_bruta="ARR T1 5KG TIO JOAO", quantidade=1, unidade="PCT", valor_unitario=28.90, valor_total=28.90),
                ItemExtraido(descricao_bruta="FEIJ PRETO 1KG NAMORADO", quantidade=2, unidade="PCT", valor_unitario=8.45, valor_total=16.90),
                ItemExtraido(descricao_bruta="PEITO FRANGO SASSAMI 1KG", quantidade=1, unidade="KG", valor_unitario=23.90, valor_total=23.90),
                ItemExtraido(descricao_bruta="OVOS VERMELHOS DZ", quantidade=2, unidade="DZ", valor_unitario=11.50, valor_total=23.00),
                ItemExtraido(descricao_bruta="BROCOLIS NINJA UN", quantidade=2, unidade="UN", valor_unitario=6.50, valor_total=13.00),
                ItemExtraido(descricao_bruta="BANANA PRATA KG", quantidade=1.6, unidade="KG", valor_unitario=7.50, valor_total=12.00),
                ItemExtraido(descricao_bruta="TOMATE ITALIANO KG", quantidade=1.2, unidade="KG", valor_unitario=9.50, valor_total=11.40),
                ItemExtraido(descricao_bruta="AZEITE OLIVA EXT VIRG 500ML", quantidade=1, unidade="UN", valor_unitario=39.90, valor_total=39.90),
                ItemExtraido(descricao_bruta="LEITE INTEGRAL UHT 1L", quantidade=4, unidade="UN", valor_unitario=4.85, valor_total=19.40),
                ItemExtraido(descricao_bruta="REFRIG COLA 2L", quantidade=1, unidade="UN", valor_unitario=10.45, valor_total=10.45),
                ItemExtraido(descricao_bruta="BISC RECH CHOC 140G", quantidade=2, unidade="PCT", valor_unitario=4.40, valor_total=8.80),
                ItemExtraido(descricao_bruta="DETERGENTE LIQ NEUTRO 500ML", quantidade=3, unidade="UN", valor_unitario=3.00, valor_total=9.00),
            ],
        ),
        NotaExtraida(
            chave_acesso="43261188210445000280650030002298111000881234",
            url_origem="exemplo://asun-atacarejo-semana-2",
            estabelecimento="SUPERMERCADOS ASUN ATACAREJO",
            categoria_estabelecimento="Mercado",
            data_compra="2026-11-26",
            valor_total=187.05,
            origem="exemplo",
            itens=[
                # 6 itens repetidos da Nota 1 -> geram Cache Hits (0 tokens!)
                ItemExtraido(descricao_bruta="ARR T1 5KG TIO JOAO", quantidade=1, unidade="PCT", valor_unitario=27.90, valor_total=27.90),
                ItemExtraido(descricao_bruta="FEIJ PRETO 1KG NAMORADO", quantidade=2, unidade="PCT", valor_unitario=7.90, valor_total=15.80),
                ItemExtraido(descricao_bruta="OVOS VERMELHOS DZ", quantidade=2, unidade="DZ", valor_unitario=10.90, valor_total=21.80),
                ItemExtraido(descricao_bruta="BANANA PRATA KG", quantidade=1.5, unidade="KG", valor_unitario=6.90, valor_total=10.35),
                ItemExtraido(descricao_bruta="LEITE INTEGRAL UHT 1L", quantidade=6, unidade="UN", valor_unitario=4.50, valor_total=27.00),
                ItemExtraido(descricao_bruta="DETERGENTE LIQ NEUTRO 500ML", quantidade=2, unidade="UN", valor_unitario=2.80, valor_total=5.60),
                # 4 itens novos
                ItemExtraido(descricao_bruta="AVEIA FLOCOS FINOS 500G", quantidade=2, unidade="PCT", valor_unitario=7.20, valor_total=14.40),
                ItemExtraido(descricao_bruta="IOGURTE NATURAL INT 170G", quantidade=4, unidade="UN", valor_unitario=4.10, valor_total=16.40),
                ItemExtraido(descricao_bruta="SABAO PO ROUPAS 1.6KG", quantidade=1, unidade="CX", valor_unitario=24.90, valor_total=24.90),
                ItemExtraido(descricao_bruta="PAPEL HIG FOLHA DUPLA 12UN", quantidade=1, unidade="PCT", valor_unitario=22.90, valor_total=22.90),
            ],
        ),
        NotaExtraida(
            chave_acesso="43261290123456000499650020003311001000991122",
            url_origem="exemplo://nacional-conveniencia-semana-3",
            estabelecimento="SUPERMERCADO NACIONAL EXPRESS",
            categoria_estabelecimento="Mercado",
            data_compra="2026-12-03",
            valor_total=181.30,
            origem="exemplo",
            itens=[
                # 3 itens repetidos (cache hit) + itens ultraprocessados/bebidas para testar alertas
                ItemExtraido(descricao_bruta="REFRIG COLA 2L", quantidade=3, unidade="UN", valor_unitario=11.50, valor_total=34.50),
                ItemExtraido(descricao_bruta="BISC RECH CHOC 140G", quantidade=4, unidade="PCT", valor_unitario=4.90, valor_total=19.60),
                ItemExtraido(descricao_bruta="BANANA PRATA KG", quantidade=1.0, unidade="KG", valor_unitario=10.90, valor_total=10.90),
                ItemExtraido(descricao_bruta="SALGADINHO MILHO QUEIJO 140G", quantidade=3, unidade="PCT", valor_unitario=9.90, valor_total=29.70),
                ItemExtraido(descricao_bruta="PIZZA CONGELADA CALABRESA 460G", quantidade=2, unidade="UN", valor_unitario=21.90, valor_total=43.80),
                ItemExtraido(descricao_bruta="CERVEJA PURO MALTE LN 6UN", quantidade=1, unidade="PACK", valor_unitario=32.90, valor_total=32.90),
                ItemExtraido(descricao_bruta="MACARRAO INSTANTANEO 85G", quantidade=3, unidade="PCT", valor_unitario=3.30, valor_total=9.90),
            ],
        ),
        NotaExtraida(
            chave_acesso="43261292665611001504650040004400221000554433",
            url_origem="exemplo://panvel-farmacia-semana-3",
            estabelecimento="DIMED S/A FARMACIA PANVEL",
            categoria_estabelecimento="Farmácia",
            data_compra="2026-12-06",
            valor_total=154.60,
            origem="exemplo",
            itens=[
                ItemExtraido(descricao_bruta="DIPIRONA MONOIDRATADA 500MG 20CP", quantidade=1, unidade="CX", valor_unitario=12.90, valor_total=12.90),
                ItemExtraido(descricao_bruta="VITAMINA D3 2000UI 60CAPS", quantidade=1, unidade="FR", valor_unitario=44.90, valor_total=44.90),
                ItemExtraido(descricao_bruta="PROTETOR SOLAR FPS 50 200ML", quantidade=1, unidade="UN", valor_unitario=68.90, valor_total=68.90),
                ItemExtraido(descricao_bruta="CREME DENTAL FLUOR 90G", quantidade=2, unidade="UN", valor_unitario=7.45, valor_total=14.90),
                ItemExtraido(descricao_bruta="SABONETE BARRA HIDRATANTE 90G", quantidade=2, unidade="UN", valor_unitario=6.50, valor_total=13.00),
            ],
        ),
        NotaExtraida(
            chave_acesso="43261204111222000177650050005599881000776655",
            url_origem="exemplo://casa-eletronicos-e-lazer-semana-4",
            estabelecimento="LEROY & DELIVERY URBANO",
            categoria_estabelecimento="Casa & Eletrônicos",
            data_compra="2026-12-10",
            valor_total=248.70,
            origem="exemplo",
            itens=[
                # Itens não biológicos -> saude_biologica = None (N/A)
                ItemExtraido(descricao_bruta="CABO USB-C TURBO 2M", quantidade=1, unidade="UN", valor_unitario=49.90, valor_total=49.90),
                ItemExtraido(descricao_bruta="LAMPADA LED 9W BRANCA", quantidade=3, unidade="UN", valor_unitario=12.90, valor_total=38.70),
                ItemExtraido(descricao_bruta="EXTENSAO ELETRICA 5 TOMADAS", quantidade=1, unidade="UN", valor_unitario=45.90, valor_total=45.90),
                # Gastos de lazer/delivery para testar alertas gerais
                ItemExtraido(descricao_bruta="COMBO PIZZA GRANDE DELIVERY", quantidade=1, unidade="UN", valor_unitario=89.90, valor_total=89.90),
                ItemExtraido(descricao_bruta="SOBREMESA BROWNIE DELIVERY", quantidade=1, unidade="UN", valor_unitario=24.30, valor_total=24.30),
            ],
        ),
    ]


def obter_mapa_notas_exemplo() -> Dict[str, NotaExtraida]:
    """Retorna um dicionário amigável (rótulo -> NotaExtraida) para seleção individual na UI."""
    notas = obter_notas_exemplo()
    rotulos = [
        "1. Supermercado Zaffari (Base saudável + 2 ultraprocessados)",
        "2. Atacarejo Asun (6 itens repetidos → demonstra Cache Hits!)",
        "3. Supermercado Nacional (Ultraprocessados + bebidas → dispara alertas)",
        "4. Farmácia Panvel (Medicamentos, preventivo e higiene)",
        "5. Casa/Eletrônicos & Delivery (Cabo USB/LED N/A + Delivery)",
    ]
    return dict(zip(rotulos, notas))
