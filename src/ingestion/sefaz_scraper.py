"""Scraper e parsers resilientes para NFC-e (URL SEFAZ-RS, arquivo HTML salvo e XML oficial)."""

from __future__ import annotations

import os
import re
import ssl
import subprocess
import tempfile
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import date
from typing import List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from src.models.schemas import CategoriaEstabelecimento, ItemExtraido, NotaExtraida, OrigemNota

SEFAZ_HTTPX_TIMEOUT = httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)
SEFAZ_CURL_CONNECT_TIMEOUT = 6
SEFAZ_CURL_MAX_TIME = 10
SEFAZ_SUBPROCESS_TIMEOUT = 12
SEFAZ_TOTAL_BUDGET_SECONDS = 22.0

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "Upgrade-Insecure-Requests": "1",
    "Cache-Control": "no-cache",
}

_SEFAZ_HOST_MARKERS = (
    "sefaz",
    "fazenda",
    "svrs",
    "nfce",
    "nfe",
    "receita",
    "dfe",
    "sefin",
    "sefa",
    "sef.",
    "sat.",
)

MAX_FILE_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


class SefazScrapingError(RuntimeError):
    """Erro amigável levantado quando a SEFAZ bloqueia, expira ou o arquivo não contém itens válidos."""


def _normalizar_cabecalho(texto: str) -> str:
    sem_acentos = "".join(
        ch for ch in unicodedata.normalize("NFKD", texto or "") if not unicodedata.combining(ch)
    )
    return re.sub(r"[^a-z0-9]+", " ", sem_acentos.lower()).strip()


def _decodificar_bytes_texto(conteudo: bytes) -> str:
    """Decodifica arquivos HTML/XML salvos pelo navegador (UTF-8 com/sem BOM ou CP1252/Latin-1)."""
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return conteudo.decode(encoding)
        except UnicodeDecodeError:
            continue
    return conteudo.decode("utf-8", errors="replace")


def _parse_numero_br(texto: str, default: float = 0.0) -> float:
    """Converte números em formato brasileiro ('1.234,56' ou '12,50') ou padrão ('12.50') para float."""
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
    """Extrai a chave de acesso numérica de 44 dígitos de uma URL, atributo XML ou texto HTML."""
    if not texto:
        return None
    compacto = re.sub(r"[\s\-\.]", "", texto)
    match = re.search(r"(\d{44})", compacto)
    return match.group(1) if match else None


def extrair_data_iso(texto: str) -> str:
    """Extrai data de emissão (priorizando rótulo 'Emissão') e converte para YYYY-MM-DD."""
    texto_limpo = texto or ""
    # Prioriza data logo após "Data de Emissão" / "Emissão"
    match_emissao = re.search(
        r"emiss[aã]o\s*:?\s*(\d{2})/(\d{2})/(\d{4})",
        texto_limpo,
        flags=re.IGNORECASE,
    )
    if match_emissao:
        dia, mes, ano = match_emissao.groups()
        return f"{ano}-{mes}-{dia}"

    match_iso = re.search(r"(\d{4}-\d{2}-\d{2})", texto_limpo)
    if match_iso:
        return match_iso.group(1)

    match_br = re.search(r"(\d{2})/(\d{2})/(\d{4})", texto_limpo)
    if match_br:
        dia, mes, ano = match_br.groups()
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
    """Parser para o layout moderno/mobile SVRS/SEFAZ (`#tabResult` + spans `txtTit`)."""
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
    """Parser para o layout tabular clássico SEFAZ-RS (`td.NFCDetalhe_Item`)."""
    itens: List[ItemExtraido] = []
    for tr in soup.find_all("tr"):
        celulas = tr.find_all("td", class_=re.compile(r"NFCDetalhe_Item", re.IGNORECASE))
        if len(celulas) < 6:
            continue
        # Padrão SEFAZ-RS: [Código, Descrição, Qtde, Un, Vl Unit, Vl Total]
        descricao = " ".join(celulas[1].get_text(" ", strip=True).split())
        if not descricao or _normalizar_cabecalho(descricao) in ("descricao", "produto"):
            continue

        qtd = _parse_numero_br(celulas[2].get_text(" ", strip=True), default=1.0)
        if qtd <= 0:
            qtd = 1.0
        unidade = (celulas[3].get_text(" ", strip=True) or "UN").upper()[:10]
        valor_unitario = _parse_numero_br(celulas[4].get_text(" ", strip=True), default=0.0)
        valor_total = _parse_numero_br(celulas[5].get_text(" ", strip=True), default=0.0)

        if valor_total <= 0 and valor_unitario > 0:
            valor_total = round(valor_unitario * qtd, 2)
        if valor_unitario <= 0 and valor_total > 0:
            valor_unitario = round(valor_total / qtd, 2)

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


def _extrair_itens_tabela_xslt_rs(soup: BeautifulSoup) -> List[ItemExtraido]:
    """Parser para o layout desktop XSLT 1.10 da Receita Estadual RS (tabela com cabeçalho de 6 colunas)."""
    for tabela in soup.find_all("table"):
        linhas = tabela.find_all("tr")
        if len(linhas) < 2:
            continue

        # Localiza linha de cabeçalho contendo "codigo" + "descricao" + ("qtde" ou "qtd") + ("vl total" ou "total")
        idx_cabecalho = None
        for idx, tr in enumerate(linhas):
            cels = tr.find_all(["th", "td"], recursive=False)
            if len(cels) < 6:
                continue
            nomes = [_normalizar_cabecalho(c.get_text(" ", strip=True)) for c in cels]
            junto = " | ".join(nomes)
            if "codigo" in junto and "descricao" in junto and ("qtd" in junto or "qtde" in junto) and "total" in junto:
                idx_cabecalho = idx
                break

        if idx_cabecalho is None:
            continue

        itens: List[ItemExtraido] = []
        for tr in linhas[idx_cabecalho + 1 :]:
            cels = tr.find_all("td", recursive=False)
            if len(cels) < 6:
                continue
            descricao = " ".join(cels[1].get_text(" ", strip=True).split())
            desc_norm = _normalizar_cabecalho(descricao)
            if not descricao or desc_norm in ("descricao", "valor total", "total"):
                continue

            qtd_txt = cels[2].get_text(" ", strip=True)
            vunit_txt = cels[4].get_text(" ", strip=True)
            vtotal_txt = cels[5].get_text(" ", strip=True)
            if not re.search(r"\d", vtotal_txt) and not re.search(r"\d", vunit_txt):
                continue

            qtd = _parse_numero_br(qtd_txt, default=1.0)
            if qtd <= 0:
                qtd = 1.0
            unidade = (cels[3].get_text(" ", strip=True) or "UN").upper()[:10]
            valor_unitario = _parse_numero_br(vunit_txt, default=0.0)
            valor_total = _parse_numero_br(vtotal_txt, default=0.0)

            if valor_total <= 0 and valor_unitario > 0:
                valor_total = round(valor_unitario * qtd, 2)
            if valor_unitario <= 0 and valor_total > 0:
                valor_unitario = round(valor_total / qtd, 2)

            itens.append(
                ItemExtraido(
                    descricao_bruta=descricao,
                    quantidade=round(qtd, 3),
                    unidade=unidade,
                    valor_unitario=round(valor_unitario, 2),
                    valor_total=round(valor_total, 2),
                )
            )
        if itens:
            return itens
    return []


def _extrair_estabelecimento_html(soup: BeautifulSoup) -> str:
    """Extrai o nome do estabelecimento suportando layouts SVRS e XSLT 1.10 desktop da SEFAZ-RS."""
    ignorar_prefixos = (
        "cnpj",
        "ie:",
        "documento auxiliar",
        "danfe",
        "consulta",
        "versao xslt",
        "versão xslt",
        "chave de acesso",
    )
    for selector in ("#u20", ".txtTopo", ".NFCCabecalho_SubTitulo", ".NFCCabecalho_Titulo"):
        for el in soup.select(selector):
            texto = " ".join(el.get_text(" ", strip=True).split())
            if not texto:
                continue
            low = texto.lower()
            if any(low.startswith(pref) for pref in ignorar_prefixos):
                continue
            # Ignora textos que são apenas números/CNPJ/endereço curto
            if re.fullmatch(r"[\d\.\-/\s]+", texto):
                continue
            return texto

    # Fallback para XSLT 1.10: texto imediatamente acima da linha "CNPJ:" em células de cabeçalho
    for td in soup.find_all(["td", "div", "span", "b", "strong"]):
        texto = " ".join(td.get_text(" ", strip=True).split())
        if "cnpj:" in texto.lower() and len(texto) < 220:
            antes_cnpj = re.split(r"cnpj\s*:", texto, flags=re.IGNORECASE)[0].strip(" -|")
            if len(antes_cnpj) >= 3 and not any(antes_cnpj.lower().startswith(p) for p in ignorar_prefixos):
                return antes_cnpj

    return "Estabelecimento NFC-e"


def _extrair_valor_total_html(soup: BeautifulSoup, texto_pagina: str, itens: List[ItemExtraido]) -> float:
    """Extrai o valor total oficial da nota no HTML (SVRS ou XSLT 1.10), com fallback para soma dos itens."""
    for selector in (".totalNumb.txtMax", "span.totalNumb"):
        el = soup.select_one(selector)
        if el:
            val = _parse_numero_br(el.get_text(" ", strip=True), default=0.0)
            if val > 0:
                return round(val, 2)

    # Padrão XSLT 1.10: "Valor total R$ 123,45" ou "Valor a pagar R$ 123,45"
    for padrao in (
        r"valor\s+a\s+pagar\s*r?\$?\s*:?\s*([\d\.]+,\d{2})",
        r"valor\s+total\s*r?\$?\s*:?\s*([\d\.]+,\d{2})",
    ):
        match = re.search(padrao, texto_pagina, flags=re.IGNORECASE)
        if match:
            val = _parse_numero_br(match.group(1), default=0.0)
            if val > 0:
                return round(val, 2)

    return round(sum(item.valor_total for item in itens), 2)


def encontrar_url_iframe_sefaz(html: str) -> Optional[str]:
    """Detecta o `<iframe id="iframeConteudo">` ou iframe da SEFAZ (`SAT-WEB-NFE-NFC` / `QrCodeNFce`)."""
    soup = BeautifulSoup(html or "", "lxml")
    iframes = soup.find_all("iframe", src=True)
    if not iframes:
        return None

    ignorar_srcs = ("about:blank", "javascript:", "recaptcha", "hcaptcha", "googletagmanager", "doubleclick")

    def _src_valido(tag) -> Optional[str]:
        src = (tag.get("src") or "").strip()
        if not src:
            return None
        low = src.lower()
        if any(bad in low for bad in ignorar_srcs):
            return None
        return src

    # 1. Prioridade máxima: id="iframeConteudo" (padrão oficial SEFAZ-RS)
    for tag in iframes:
        if (tag.get("id") or "").strip().lower() == "iframeconteudo":
            src = _src_valido(tag)
            if src:
                return src

    # 2. Prioridade secundária: src apontando para SAT-WEB-NFE-NFC / QrCodeNFce / NFC-e
    for tag in iframes:
        src = _src_valido(tag)
        if src and any(k in src.lower() for k in ("sat-web-nfe-nfc", "qrcodenfce", "nfce", "danfe")):
            return src

    # 3. Fallback: se houver apenas 1 iframe válido na página-moldura
    validos = [s for s in (_src_valido(t) for t in iframes) if s]
    if len(validos) == 1:
        return validos[0]

    return None


def _html_tem_tabela_itens_direta(soup: BeautifulSoup) -> bool:
    """Verifica rapidamente se o HTML atual já contém itens extraíveis sem precisar seguir iframe."""
    return bool(
        _extrair_itens_layout_svrs(soup)
        or _extrair_itens_layout_sefaz_rs_classico(soup)
        or _extrair_itens_tabela_xslt_rs(soup)
    )


def parsear_html_sefaz(
    html: str,
    url_origem: Optional[str] = None,
    origem: OrigemNota = "url",
) -> NotaExtraida:
    """Extrai os dados estruturados de uma NFC-e a partir do HTML (URL ou arquivo salvo da SEFAZ-RS)."""
    soup = BeautifulSoup(html or "", "lxml")
    texto_pagina = soup.get_text(" ", strip=True)

    itens = _extrair_itens_layout_svrs(soup)
    if not itens:
        itens = _extrair_itens_layout_sefaz_rs_classico(soup)
    if not itens:
        itens = _extrair_itens_tabela_xslt_rs(soup)

    if not itens:
        iframe_src = encontrar_url_iframe_sefaz(html)
        if iframe_src and origem == "arquivo_html":
            raise SefazScrapingError(
                "Este arquivo .html contém apenas a página-moldura da SEFAZ (<iframe id='iframeConteudo'>), "
                "sem a tabela de itens. Ao salvar a página como 'Página da Web, completa' no navegador, "
                "abra a pasta `_files` gerada ao lado do arquivo e selecione o arquivo `SAT-WEB-NFE-NFC_1.html`."
            )

        texto_lower = texto_pagina.lower()
        if any(sinal in texto_lower for sinal in ("captcha", "não sou um robô", "acesso negado", "hcaptcha", "recaptcha")):
            raise SefazScrapingError(
                "O portal da SEFAZ exigiu verificação anti-robô (CAPTCHA) nesta consulta. "
                "Abra a URL no seu navegador, salve a página como .html (Ctrl+S) e importe na aba "
                "'📄 Arquivo' (usando o arquivo `SAT-WEB-NFE-NFC_1.html` da pasta `_files` se houver iframe), "
                "ou utilize as notas de exemplo embutidas."
            )
        raise SefazScrapingError(
            "Não foi possível localizar a lista de itens no HTML da NFC-e. "
            "Verifique se o arquivo/URL contém o cupom completo (layout SEFAZ-RS) ou use uma nota de exemplo."
        )

    estabelecimento = _extrair_estabelecimento_html(soup)
    chave_acesso = extrair_chave_acesso(url_origem or "") or extrair_chave_acesso(texto_pagina)
    data_compra = extrair_data_iso(texto_pagina)
    valor_total = _extrair_valor_total_html(soup, texto_pagina, itens)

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


def _xml_local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _xml_find_first(root: ET.Element, local_name: str) -> Optional[ET.Element]:
    for el in root.iter():
        if _xml_local_name(el.tag) == local_name:
            return el
    return None


def _xml_find_child(parent: Optional[ET.Element], local_name: str) -> Optional[ET.Element]:
    if parent is None:
        return None
    for child in parent:
        if _xml_local_name(child.tag) == local_name:
            return child
    return None


def _xml_child_text(parent: Optional[ET.Element], local_name: str) -> str:
    el = _xml_find_child(parent, local_name)
    if el is None or el.text is None:
        return ""
    return " ".join(el.text.strip().split())


def parsear_xml_nfce(
    xml_conteudo: str | bytes,
    nome_arquivo: Optional[str] = None,
) -> NotaExtraida:
    """Extrai dados estruturados do XML oficial da NFC-e usando apenas `xml.etree.ElementTree`."""
    texto_xml = _decodificar_bytes_texto(xml_conteudo) if isinstance(xml_conteudo, bytes) else (xml_conteudo or "")
    if not texto_xml.strip():
        raise SefazScrapingError("O arquivo XML enviado está vazio.")

    try:
        root = ET.fromstring(texto_xml.strip())
    except ET.ParseError as exc:
        raise SefazScrapingError(
            "O arquivo XML não pôde ser lido (XML malformado). "
            "Verifique se enviou o XML oficial da NFC-e."
        ) from exc

    inf_nfe = _xml_find_first(root, "infNFe")
    if inf_nfe is None:
        raise SefazScrapingError(
            "Estrutura de NFC-e inválida: bloco <infNFe> não encontrado no XML."
        )

    # Estabelecimento: emit/xNome (fallback emit/xFant)
    emit = _xml_find_child(inf_nfe, "emit")
    estabelecimento = (
        _xml_child_text(emit, "xNome")
        or _xml_child_text(emit, "xFant")
        or "Estabelecimento NFC-e"
    )

    # Data de emissão: ide/dhEmi (ou ide/dEmi)
    ide = _xml_find_child(inf_nfe, "ide")
    dh_emi = _xml_child_text(ide, "dhEmi") or _xml_child_text(ide, "dEmi")
    data_compra = extrair_data_iso(dh_emi)

    # Chave de acesso: infNFe/@Id ou chNFe
    chave_acesso = extrair_chave_acesso(inf_nfe.attrib.get("Id", ""))
    if not chave_acesso:
        ch_nfe_el = _xml_find_first(root, "chNFe")
        if ch_nfe_el is not None and ch_nfe_el.text:
            chave_acesso = extrair_chave_acesso(ch_nfe_el.text)

    # Itens: det/prod (xProd, qCom, uCom, vUnCom, vProd)
    itens: List[ItemExtraido] = []
    for child in inf_nfe:
        if _xml_local_name(child.tag) != "det":
            continue
        prod = _xml_find_child(child, "prod")
        if prod is None:
            continue

        descricao = _xml_child_text(prod, "xProd")
        if not descricao:
            continue

        qtd = _parse_numero_br(_xml_child_text(prod, "qCom"), default=1.0)
        if qtd <= 0:
            qtd = 1.0
        unidade = (_xml_child_text(prod, "uCom") or "UN").upper()[:10]
        valor_unitario = _parse_numero_br(_xml_child_text(prod, "vUnCom"), default=0.0)
        valor_total = _parse_numero_br(_xml_child_text(prod, "vProd"), default=0.0)

        if valor_total <= 0 and valor_unitario > 0:
            valor_total = round(valor_unitario * qtd, 2)
        if valor_unitario <= 0 and valor_total > 0:
            valor_unitario = round(valor_total / qtd, 2)

        itens.append(
            ItemExtraido(
                descricao_bruta=descricao,
                quantidade=round(qtd, 3),
                unidade=unidade,
                valor_unitario=round(valor_unitario, 2),
                valor_total=round(valor_total, 2),
            )
        )

    if not itens:
        raise SefazScrapingError("Nenhum item (<det><prod>) foi encontrado no arquivo XML da NFC-e.")

    # Valor total: total/ICMSTot/vNF (fallback: soma dos itens)
    total_el = _xml_find_child(inf_nfe, "total")
    icms_tot = _xml_find_child(total_el, "ICMSTot")
    valor_nf = _parse_numero_br(_xml_child_text(icms_tot, "vNF"), default=0.0)
    valor_total = round(valor_nf, 2) if valor_nf > 0 else round(sum(i.valor_total for i in itens), 2)

    url_origem = f"arquivo://{nome_arquivo}" if nome_arquivo else "arquivo://nfce.xml"
    return NotaExtraida(
        chave_acesso=chave_acesso,
        url_origem=url_origem,
        estabelecimento=estabelecimento,
        categoria_estabelecimento=inferir_categoria_estabelecimento(estabelecimento),
        data_compra=data_compra,
        valor_total=valor_total,
        origem="arquivo_xml",
        itens=itens,
    )


def extrair_nota_de_arquivo(conteudo_bytes: bytes, nome_arquivo: str) -> NotaExtraida:
    """Importa uma NFC-e diretamente de um arquivo `.html`/`.htm` salvo ou `.xml` oficial (sem HTTP)."""
    if not conteudo_bytes:
        raise SefazScrapingError("O arquivo enviado está vazio.")
    if len(conteudo_bytes) > MAX_FILE_UPLOAD_BYTES:
        raise SefazScrapingError("Arquivo muito grande. O limite máximo permitido é de 10 MB.")

    nome_limpo = (nome_arquivo or "nota").strip()
    ext = nome_limpo.lower().rsplit(".", 1)[-1] if "." in nome_limpo else ""

    if ext == "xml":
        return parsear_xml_nfce(conteudo_bytes, nome_arquivo=nome_limpo)

    if ext in ("html", "htm"):
        html_texto = _decodificar_bytes_texto(conteudo_bytes)
        return parsear_html_sefaz(
            html=html_texto,
            url_origem=f"arquivo://{nome_limpo}",
            origem="arquivo_html",
        )

    raise SefazScrapingError(
        "Formato não suportado. Envie um arquivo .html/.htm salvo da SEFAZ ou o .xml oficial da NFC-e."
    )


def criar_ssl_context_sefaz() -> ssl.SSLContext:
    """Cria SSLContext compatível com servidores SEFAZ em Python 3.12 / OpenSSL 3.

    Mantém verificação de certificado ativa, habilitando renegociação legada,
    SECLEVEL=1 e teto TLS 1.2 para evitar resets de conexão (WinError 10054).
    """
    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)
    ctx.set_ciphers("DEFAULT:@SECLEVEL=1")
    if hasattr(ssl, "OP_LEGACY_SERVER_CONNECT"):
        ctx.options |= ssl.OP_LEGACY_SERVER_CONNECT
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def url_permitida_para_curl(url: str) -> bool:
    """Valida estritamente a URL antes de acionar o fallback via `curl` nativo do SO."""
    url_limpa = (url or "").strip()
    if not url_limpa or url_limpa.startswith("-"):
        return False
    if any(ch in url_limpa for ch in ("\r", "\n", "\x00")):
        return False

    parsed = urlparse(url_limpa)
    if parsed.scheme not in ("http", "https"):
        return False
    hostname = (parsed.hostname or "").lower()
    if not hostname or not hostname.endswith(".gov.br"):
        return False
    return any(marker in hostname for marker in _SEFAZ_HOST_MARKERS)


def _eh_erro_conexao_ou_ssl(exc: Exception) -> bool:
    if isinstance(
        exc,
        (
            httpx.ConnectError,
            httpx.ReadError,
            httpx.RemoteProtocolError,
            ConnectionResetError,
            ssl.SSLError,
            OSError,
        ),
    ):
        return True
    texto = str(exc).lower()
    return any(k in texto for k in ("10054", "connection reset", "forcibly closed", "ssl", "eof occurred"))


def _candidatas_protocolo(url: str) -> List[str]:
    """Se a URL vier em `http://`, inclui também a variante `https://` como tentativa automática."""
    if url.lower().startswith("http://"):
        return [url, "https://" + url[7:]]
    return [url]


def _buscar_com_httpx_client(client: httpx.Client, url: str) -> Tuple[str, str]:
    """Executa GET inicial e segue `<iframe id='iframeConteudo'>` na mesma sessão `httpx.Client`."""
    resp = client.get(url)
    resp.raise_for_status()
    url_final = str(resp.url)
    html = resp.text

    soup = BeautifulSoup(html, "lxml")
    if not _html_tem_tabela_itens_direta(soup):
        iframe_src = encontrar_url_iframe_sefaz(html)
        if iframe_src:
            iframe_url = urljoin(url_final, iframe_src)
            try:
                resp_iframe = client.get(iframe_url, headers={"Referer": url_final})
                resp_iframe.raise_for_status()
                html = resp_iframe.text
                url_final = str(resp_iframe.url)
            except httpx.HTTPError:
                pass
    return html, url_final


def _executar_curl_unico(
    url: str,
    *,
    connect_timeout: int = SEFAZ_CURL_CONNECT_TIMEOUT,
    max_time: int = SEFAZ_CURL_MAX_TIME,
    referer: Optional[str] = None,
    cookie_jar: Optional[str] = None,
) -> str:
    """Executa `curl` nativo sem `shell=True`, com timeouts rígidos e `stdin=DEVNULL`."""
    if not url_permitida_para_curl(url):
        raise SefazScrapingError(
            "Fallback via curl bloqueado por segurança: domínio não reconhecido como portal oficial da SEFAZ."
        )

    cmd = [
        "curl",
        "-sS",
        "-L",
        "--connect-timeout",
        str(int(connect_timeout)),
        "--max-time",
        str(int(max_time)),
        "--compressed",
        "-A",
        DEFAULT_HEADERS["User-Agent"],
        "-H",
        f"Accept: {DEFAULT_HEADERS['Accept']}",
        "-H",
        f"Accept-Language: {DEFAULT_HEADERS['Accept-Language']}",
        "-H",
        "Upgrade-Insecure-Requests: 1",
    ]
    if referer and url_permitida_para_curl(referer):
        cmd.extend(["-e", referer])
    if cookie_jar:
        cmd.extend(["-c", cookie_jar, "-b", cookie_jar])
    cmd.extend(["--", url])

    proc = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        shell=False,
        timeout=SEFAZ_SUBPROCESS_TIMEOUT,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        stderr_txt = _decodificar_bytes_texto(proc.stderr or b"").strip()
        raise RuntimeError(f"curl retornou código {proc.returncode}: {stderr_txt[:180]}")
    return _decodificar_bytes_texto(proc.stdout)


def _buscar_com_curl_fallback(url: str, *, deadline: Optional[float] = None) -> str:
    """Fallback via `curl` nativo do SO (Schannel/OpenSSL do sistema), seguindo iframe dentro do orçamento."""
    cookie_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(prefix="sefaz_cookies_", suffix=".txt", delete=False) as tf:
            cookie_path = tf.name

        max_time_1 = SEFAZ_CURL_MAX_TIME
        if deadline is not None:
            restante = int(deadline - time.monotonic())
            if restante < 2:
                raise httpx.TimeoutException("Orçamento total de coleta da SEFAZ esgotado.")
            max_time_1 = max(2, min(SEFAZ_CURL_MAX_TIME, restante))

        html = _executar_curl_unico(url, max_time=max_time_1, cookie_jar=cookie_path)
        soup = BeautifulSoup(html, "lxml")
        if not _html_tem_tabela_itens_direta(soup):
            iframe_src = encontrar_url_iframe_sefaz(html)
            if iframe_src:
                iframe_url = urljoin(url, iframe_src)
                if url_permitida_para_curl(iframe_url):
                    max_time_2 = SEFAZ_CURL_MAX_TIME
                    if deadline is not None:
                        restante = int(deadline - time.monotonic())
                        if restante < 2:
                            return html
                        max_time_2 = max(2, min(SEFAZ_CURL_MAX_TIME, restante))
                    try:
                        html = _executar_curl_unico(
                            iframe_url,
                            max_time=max_time_2,
                            referer=url,
                            cookie_jar=cookie_path,
                        )
                    except Exception:
                        pass
        return html
    finally:
        if cookie_path and os.path.exists(cookie_path):
            try:
                os.unlink(cookie_path)
            except OSError:
                pass


def extrair_nota_da_url(
    url: str,
    origem: OrigemNota = "url",
    timeout: Optional[httpx.Timeout | float] = None,
    http_client: Optional[httpx.Client] = None,
    total_budget_seconds: float = SEFAZ_TOTAL_BUDGET_SECONDS,
) -> NotaExtraida:
    """Consulta a URL da NFC-e com timeouts rígidos e orçamento máximo (~22s)."""
    url_limpa = (url or "").strip()
    parsed = urlparse(url_limpa)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise SefazScrapingError("URL inválida. Cole o link completo iniciado por http:// ou https://.")

    httpx_timeout = SEFAZ_HTTPX_TIMEOUT if timeout is None else timeout
    deadline = time.monotonic() + total_budget_seconds
    urls_para_tentar = _candidatas_protocolo(url_limpa)
    ultimo_erro: Optional[Exception] = None
    html_obtido: Optional[str] = None
    teve_reset_ou_ssl = False

    # 1. Tentativa com httpx padrão (ou cliente injetado em testes)
    for url_alvo in urls_para_tentar:
        if time.monotonic() >= deadline:
            break
        client_proprio = http_client is None
        client = (
            httpx.Client(headers=DEFAULT_HEADERS, timeout=httpx_timeout, follow_redirects=True)
            if client_proprio
            else http_client
        )
        try:
            print(f"[SEFAZ] Tentando httpx padrão: {url_alvo[:80]}...", flush=True)
            html_obtido, _ = _buscar_com_httpx_client(client, url_alvo)
            break
        except httpx.TimeoutException as exc:
            ultimo_erro = exc
            print(f"[SEFAZ] Timeout no httpx padrão: {exc}", flush=True)
        except Exception as exc:
            ultimo_erro = exc
            if _eh_erro_conexao_ou_ssl(exc):
                teve_reset_ou_ssl = True
                print(f"[SEFAZ] Conexão/SSL resetada no httpx padrão: {exc}", flush=True)
            else:
                break
        finally:
            if client_proprio:
                client.close()

    # 2. Tentativa única com SSLContext legado SEFAZ (prioriza https:// para não empilhar tentativas)
    if html_obtido is None and teve_reset_ou_ssl and http_client is None and time.monotonic() < deadline:
        ssl_ctx = criar_ssl_context_sefaz()
        url_legado = urls_para_tentar[-1]  # se veio http://, prioriza https://
        try:
            print(f"[SEFAZ] Tentando httpx com SSL legado (TLS 1.2): {url_legado[:80]}...", flush=True)
            with httpx.Client(
                headers=DEFAULT_HEADERS,
                timeout=httpx_timeout,
                follow_redirects=True,
                verify=ssl_ctx,
            ) as client_legado:
                html_obtido, _ = _buscar_com_httpx_client(client_legado, url_legado)
        except Exception as exc:
            ultimo_erro = exc
            print(f"[SEFAZ] Falha no httpx SSL legado: {exc}", flush=True)

    # 3. Fallback final via `curl` nativo do SO (sem shell=True, timeout=12s, stdin=DEVNULL)
    if html_obtido is None and teve_reset_ou_ssl and time.monotonic() < deadline:
        url_curl = urls_para_tentar[-1]
        if url_permitida_para_curl(url_curl):
            try:
                print(f"[SEFAZ] Tentando fallback curl nativo: {url_curl[:80]}...", flush=True)
                html_obtido = _buscar_com_curl_fallback(url_curl, deadline=deadline)
            except Exception as exc:
                ultimo_erro = exc
                print(f"[SEFAZ] Falha no fallback curl: {exc}", flush=True)

    if html_obtido is None:
        if isinstance(ultimo_erro, httpx.TimeoutException) or time.monotonic() >= deadline:
            raise SefazScrapingError(
                "Tempo limite esgotado ao consultar o servidor da SEFAZ (~22s). Tente novamente, "
                "abra a URL no navegador, salve como .html e envie pela aba '📄 Arquivo', ou use as notas de exemplo."
            ) from ultimo_erro
        raise SefazScrapingError(
            "O portal da SEFAZ encerrou ou bloqueou a conexão automática (WinError 10054 / SSL). "
            "Clique na URL decodificada para abrir no seu navegador, salve a página (.html) e importe na aba '📄 Arquivo'."
        ) from ultimo_erro

    return parsear_html_sefaz(html=html_obtido, url_origem=url_limpa, origem=origem)
