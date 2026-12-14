"""Scraper e parser resiliente para consultas públicas de NFC-e (foco SEFAZ-RS / SVRS)."""

from __future__ import annotations

import re
from datetime import date
from typing import List, Optional
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from src.models.schemas import CategoriaEstabelecimento, ItemExtraido, NotaExtraida, OrigemNota

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/130.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
}


class SefazScrapingError(RuntimeError):
    """Erro amigável levantado quando a SEFAZ bloqueia, expira ou retorna HTML inesperado."""


def _parse_numero_br(texto: str, default: float = 0.0) -> float:
    """Converte números em formato brasileiro ('1.234,56' ou '12,50') para float."""
    if not texto:
        return default
    encontrado = re.search(r"\d[\d\.]*,\d+|\d+(?:\.\d+)?", texto.replace("\xa0", " "))
    if not encontrado:
        return default
    bruto = encontrado.group(0)
    if "," in bruto:
        bruto = bruto.replace(".", "").replace(",", ".")
    try:
        return float(bruto)
    except ValueError:
        return default


def extrair_chave_acesso(texto: str) -> Optional[str]:
    """Extrai a chave de acesso numérica de 44 dígitos de uma URL ou texto HTML."""
    if not texto:
        return None
    # Remove espaços/hífens entre blocos de dígitos formatados (ex: '4326 1190 ...')
    compacto = re.sub(r"[\s\-\.]", "", texto)
    match = re.search(r"(\d{44})", compacto)
    return match.group(1) if match else None


def extrair_data_iso(texto: str) -> str:
    """Extrai data DD/MM/AAAA de um texto da nota e converte para YYYY-MM-DD."""
    match = re.search(r"(\d{2})/(\d{2})/(\d{4})", texto or "")
    if match:
        dia, mes, ano = match.groups()
        return f"{ano}-{mes}-{dia}"
    return date.today().isoformat()


def inferir_categoria_estabelecimento(nome: str) -> CategoriaEstabelecimento:
    """Classifica o perfil do estabelecimento para facilitar o recorte Mercado vs. Geral."""
    n = (nome or "").lower()
    if any(k in n for k in ("farmac", "droga", "panvel", "sao joao", "raia", "pague menos")):
        return "Farmácia"
    if any(k in n for k in ("pizza", "burger", "lanch", "restaur", "sushi", "bar ", "churrasc", "ifood", "cafe", "cinema")):
        return "Lazer"
    if any(k in n for k in ("ferreira", "leroy", "cassol", "tumelero", "eletron", "kalunga", "kabum", "magalu", "magazine", "havan")):
        return "Casa & Eletrônicos"
    if any(k in n for k in ("super", "mercad", "zaffari", "bourbon", "nacional", "asun", "atacad", "carrefour", "big", "stok", "risul", "bistek", "hiper", "horti", "padaria")):
        return "Mercado"
    return "Outros"


def _extrair_itens_layout_svrs(soup: BeautifulSoup) -> List[ItemExtraido]:
    """Parser para o layout moderno SVRS/SEFAZ (`#tabResult` com spans `txtTit`, `Rqtd`, `RUN`, `RvlUnit`, `valor`)."""
    tabela = soup.find("table", id="tabResult")
    if not tabela:
        return []

    itens: List[ItemExtraido] = []
    for tr in tabela.find_all("tr"):
        titulo_el = tr.find("span", class_="txtTit")
        if not titulo_el:
            continue
        descricao = " ".join(titulo_el.get_text(" ", strip=True).split())
        if not descricao:
            continue

        qtd_el = tr.find("span", class_="Rqtd")
        un_el = tr.find("span", class_="RUN")
        vunit_el = tr.find("span", class_="RvlUnit")
        vtotal_el = tr.find("span", class_="valor")

        qtd = _parse_numero_br(qtd_el.get_text(" ", strip=True) if qtd_el else "", default=1.0)
        if qtd <= 0:
            qtd = 1.0

        unidade = "UN"
        if un_el:
            un_txt = un_el.get_text(" ", strip=True)
            un_limpa = re.sub(r"^UN\s*:\s*", "", un_txt, flags=re.IGNORECASE).strip()
            if un_limpa:
                unidade = un_limpa.upper()[:10]

        valor_total = _parse_numero_br(vtotal_el.get_text(" ", strip=True) if vtotal_el else "", default=0.0)
        valor_unitario = _parse_numero_br(vunit_el.get_text(" ", strip=True) if vunit_el else "", default=0.0)
        if valor_unitario <= 0 and valor_total > 0:
            valor_unitario = round(valor_total / qtd, 2)
        if valor_total <= 0 and valor_unitario > 0:
            valor_total = round(valor_unitario * qtd, 2)

        itens.append(
            ItemExtraido(
                descricao_bruta=descricao,
                quantidade=round(qtd, 3),
                unidade=unidade,
                valor_unitario=round(valor_unitario, 2),
                valor_total=round(valor_total, 2),
            )
        )
    return itens


def _extrair_itens_layout_sefaz_rs_classico(soup: BeautifulSoup) -> List[ItemExtraido]:
    """Parser para o layout tabular clássico da SEFAZ-RS (`tr` com células `NFCDetalhe_Item`)."""
    itens: List[ItemExtraido] = []
    for tr in soup.find_all("tr"):
        celulas = tr.find_all("td", class_=re.compile(r"NFCDetalhe_Item", re.IGNORECASE))
        if len(celulas) < 6:
            continue
        # Padrão SEFAZ-RS: [Código, Descrição, Qtde, Un, Vl Unit, Vl Total]
        descricao = " ".join(celulas[1].get_text(" ", strip=True).split())
        if not descricao or descricao.lower() in ("descrição", "descricao"):
            continue

        qtd = _parse_numero_br(celulas[2].get_text(" ", strip=True), default=1.0)
        if qtd <= 0:
            qtd = 1.0
        unidade = (celulas[3].get_text(" ", strip=True) or "UN").upper()[:10]
        valor_unitario = _parse_numero_br(celulas[4].get_text(" ", strip=True), default=0.0)
        valor_total = _parse_numero_br(celulas[5].get_text(" ", strip=True), default=0.0)

        if valor_total <= 0 and valor_unitario > 0:
            valor_total = round(valor_unitario * qtd, 2)

        itens.append(
            ItemExtraido(
                descricao_bruta=descricao,
                quantidade=round(qtd, 3),
                unidade=unidade,
                valor_unitario=round(valor_unitario, 2),
                valor_total=round(valor_total, 2),
            )
        )
    return itens


def parsear_html_sefaz(
    html: str,
    url_origem: Optional[str] = None,
    origem: OrigemNota = "url",
) -> NotaExtraida:
    """Extrai os dados estruturados de uma NFC-e a partir do HTML retornado pela SEFAZ-RS."""
    soup = BeautifulSoup(html or "", "lxml")
    texto_pagina = soup.get_text(" ", strip=True)

    # Detecta bloqueios comuns (CAPTCHA / sessão expirada)
    texto_lower = texto_pagina.lower()
    if any(sinal in texto_lower for sinal in ("captcha", "não sou um robô", "acesso negado", "hcaptcha", "recaptcha")):
        raise SefazScrapingError(
            "O portal da SEFAZ exigiu verificação anti-robô (CAPTCHA) nesta requisição. "
            "Use as notas de exemplo embutidas para continuar testando sem bloqueios."
        )

    itens = _extrair_itens_layout_svrs(soup)
    if not itens:
        itens = _extrair_itens_layout_sefaz_rs_classico(soup)

    if not itens:
        raise SefazScrapingError(
            "Não foi possível localizar a lista de itens no HTML retornado pela SEFAZ. "
            "Verifique se a URL completa do QR Code foi colada corretamente ou use uma nota de exemplo."
        )

    # Nome do estabelecimento
    estabelecimento = "Estabelecimento NFC-e"
    for selector in ("#u20", ".txtTopo", ".NFCCabecalho_SubTitulo"):
        el = soup.select_one(selector)
        if el and el.get_text(strip=True):
            estabelecimento = " ".join(el.get_text(" ", strip=True).split())
            break

    # Chave de acesso (prioriza URL, fallback no HTML)
    chave_acesso = extrair_chave_acesso(url_origem or "") or extrair_chave_acesso(texto_pagina)

    # Data da compra
    data_compra = extrair_data_iso(texto_pagina)

    # Valor total (tenta ler o total oficial da nota; fallback = soma dos itens)
    valor_total = round(sum(item.valor_total for item in itens), 2)
    total_el = soup.select_one(".totalNumb.txtMax") or soup.select_one("span.totalNumb")
    if total_el:
        total_extraido = _parse_numero_br(total_el.get_text(" ", strip=True), default=0.0)
        if total_extraido > 0:
            valor_total = round(total_extraido, 2)

    return NotaExtraida(
        chave_acesso=chave_acesso,
        url_origem=url_origem,
        estabelecimento=estabelecimento,
        categoria_estabelecimento=inferir_categoria_estabelecimento(estabelecimento),
        data_compra=data_compra,
        valor_total=valor_total,
        origem=origem,
        itens=itens,
    )


def extrair_nota_da_url(
    url: str,
    origem: OrigemNota = "url",
    timeout: int = 15,
) -> NotaExtraida:
    """Consulta a URL da NFC-e (SEFAZ-RS / SVRS), segue iframe se presente e faz o parsing."""
    url_limpa = (url or "").strip()
    parsed = urlparse(url_limpa)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise SefazScrapingError("URL inválida. Cole o link completo iniciado por http:// ou https://.")

    session = requests.Session()
    session.headers.update(DEFAULT_HEADERS)

    try:
        resp = session.get(url_limpa, timeout=timeout, allow_redirects=True)
        resp.raise_for_status()
    except requests.Timeout as exc:
        raise SefazScrapingError(
            "Tempo limite esgotado ao consultar o servidor da SEFAZ. Tente novamente ou use as notas de exemplo."
        ) from exc
    except requests.RequestException as exc:
        raise SefazScrapingError(
            f"Falha de conexão ao acessar a URL da SEFAZ ({exc}). Use o Plano B com as notas de exemplo."
        ) from exc

    html = resp.text

    # A SEFAZ-RS frequentemente encapsula o DANFE NFC-e dentro de um <iframe id="iframeConteudo">
    soup = BeautifulSoup(html, "lxml")
    iframe = soup.find("iframe", src=True)
    if iframe and "#tabResult" not in html and "NFCDetalhe_Item" not in html:
        iframe_url = urljoin(resp.url, iframe["src"])
        try:
            resp_iframe = session.get(iframe_url, timeout=timeout, allow_redirects=True)
            resp_iframe.raise_for_status()
            html = resp_iframe.text
        except requests.RequestException:
            # Mantém o HTML original caso o iframe falhe
            pass

    return parsear_html_sefaz(html=html, url_origem=url_limpa, origem=origem)
