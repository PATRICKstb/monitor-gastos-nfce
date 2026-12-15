"""Testes do módulo de ingestão (redimensionamento QR, parser SEFAZ-RS e notas de exemplo)."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path
from types import SimpleNamespace

import cv2
import httpx
import numpy as np
import pytest
from PIL import Image

from src.ai.categorizer import CategorizadorProdutos
from src.database.db import DatabaseManager
from src.ingestion import qr_reader, sefaz_scraper
from src.ingestion.qr_reader import (
    MAX_QR_IMAGE_DIMENSION,
    MAX_UPLOAD_SIZE_BYTES,
    ler_qr_code_bytes,
    redimensionar_imagem_para_qr,
)
from src.ingestion.sample_receipts import obter_notas_exemplo
from src.ingestion.sefaz_scraper import (
    SefazScrapingError,
    criar_ssl_context_sefaz,
    extrair_nota_da_url,
    extrair_nota_de_arquivo,
    parsear_html_sefaz,
    parsear_xml_nfce,
    url_permitida_para_curl,
)


def test_redimensionamento_qr_reduz_fotos_de_alta_resolucao() -> None:
    foto_celular = Image.new("RGB", (4000, 3000), color="white")
    reduzida = redimensionar_imagem_para_qr(foto_celular)
    assert max(reduzida.size) == MAX_QR_IMAGE_DIMENSION
    assert reduzida.size == (1200, 900)


def test_redimensionamento_qr_mantem_imagem_pequena() -> None:
    pequena = Image.new("RGB", (800, 600), color="white")
    resultado = redimensionar_imagem_para_qr(pequena)
    assert resultado.size == (800, 600)


def test_ler_qr_rejeita_arquivo_acima_do_limite() -> None:
    payload_grande = b"0" * (MAX_UPLOAD_SIZE_BYTES + 1)
    resultado = ler_qr_code_bytes(payload_grande)
    assert not resultado.sucesso
    assert resultado.erro is not None and "10 MB" in resultado.erro


def _gerar_imagem_qr_degradada_bytes(url: str) -> bytes:
    """Simula captura de webcam 640x480 com QR denso de NFC-e, baixo contraste, desfoque e ruído."""
    import zxingcpp

    barcode = zxingcpp.create_barcode(url, zxingcpp.BarcodeFormat.QRCode)
    qr_array = np.array(zxingcpp.write_barcode_to_image(barcode, scale=5), dtype=np.uint8)

    # Coloca o QR em um quadro 640x480 (simulando foto de webcam — não deve ser encolhido!)
    canvas = np.full((480, 640), 215, dtype=np.uint8)
    h, w = qr_array.shape[:2]
    y0 = (480 - h) // 2
    x0 = (640 - w) // 2
    canvas[y0 : y0 + h, x0 : x0 + w] = qr_array

    # Simula baixa iluminação/baixo contraste + leve desfoque + ruído determinístico
    baixo_contraste = np.clip(canvas.astype(np.float32) * 0.42 + 65.0, 0, 255).astype(np.uint8)
    desfocado = cv2.GaussianBlur(baixo_contraste, (3, 3), 0.7)
    rng = np.random.default_rng(42)
    ruido = rng.normal(0, 6.0, desfocado.shape)
    degradada = np.clip(desfocado.astype(np.float32) + ruido, 0, 255).astype(np.uint8)

    buf = io.BytesIO()
    Image.fromarray(degradada, mode="L").convert("RGB").save(buf, format="PNG")
    return buf.getvalue()


def test_ler_qr_denso_com_baixo_contraste_ruido_e_desfoque() -> None:
    url_nfce = (
        "https://www.sefaz.rs.gov.br/NFCE/NFCE-COM.aspx?"
        "p=43261293015006000113650010001045211000452110|2|1|1|8A9B0C1D2E3F"
    )
    img_bytes = _gerar_imagem_qr_degradada_bytes(url_nfce)

    resultado = ler_qr_code_bytes(img_bytes)
    assert resultado.sucesso, f"Falha ao decodificar QR degradado: {resultado.erro}"
    assert resultado.conteudo == url_nfce
    assert resultado.dimensoes_originais == (640, 480)
    assert resultado.dimensoes_processadas == (640, 480)  # Webcam 640x480 nunca é encolhida!


def test_ler_qr_fallback_opencv_sem_zxing(monkeypatch: pytest.MonkeyPatch) -> None:
    url_nfce = "https://www.sefaz.rs.gov.br/NFCE/NFCE-COM.aspx?p=43261200000000000000650010000000011000000010"
    img_bytes = _gerar_imagem_qr_degradada_bytes(url_nfce)

    # Força o caminho de fallback do OpenCV simulando zxing-cpp ausente
    monkeypatch.setattr(qr_reader, "zxingcpp", None)
    resultado = ler_qr_code_bytes(img_bytes)
    assert resultado.sucesso, f"Fallback OpenCV falhou em QR degradado: {resultado.erro}"
    assert resultado.conteudo == url_nfce
    assert resultado.metodo is not None and resultado.metodo.startswith("opencv_")


def test_parser_html_sefaz_layout_svrs() -> None:
    html = """
    <html>
      <body>
        <div id="u20">COMPANHIA ZAFFARI COMERCIO</div>
        <table id="tabResult">
          <tr>
            <td>
              <span class="txtTit">ARR T1 5KG TIO JOAO</span>
              <span class="Rqtd">Qtde.: 1</span>
              <span class="RUN">UN: PCT</span>
              <span class="RvlUnit">Vl. Unit.: 28,90</span>
            </td>
            <td><span class="valor">28,90</span></td>
          </tr>
          <tr>
            <td>
              <span class="txtTit">BANANA PRATA KG</span>
              <span class="Rqtd">Qtde.: 1,500</span>
              <span class="RUN">UN: KG</span>
              <span class="RvlUnit">Vl. Unit.: 7,00</span>
            </td>
            <td><span class="valor">10,50</span></td>
          </tr>
        </table>
        <span class="totalNumb txtMax">39,40</span>
        <div>Emissão: 12/12/2026 - Chave: 43261293015006000113650010001045211000452119</div>
      </body>
    </html>
    """
    nota = parsear_html_sefaz(html, url_origem="https://www.sefaz.rs.gov.br/NFCE/NFCE-COM.aspx?p=43261293015006000113650010001045211000452119")
    assert nota.estabelecimento == "COMPANHIA ZAFFARI COMERCIO"
    assert nota.categoria_estabelecimento == "Mercado"
    assert nota.data_compra == "2026-12-12"
    assert nota.valor_total == 39.40
    assert len(nota.itens) == 2
    assert nota.itens[1].quantidade == 1.5


def test_parser_html_sefaz_layout_classico_rs() -> None:
    html = """
    <html>
      <body>
        <div class="NFCCabecalho_SubTitulo">FARMACIA PANVEL LTDA</div>
        <table>
          <tr>
            <td class="NFCDetalhe_Item">001</td>
            <td class="NFCDetalhe_Item">DIPIRONA 500MG</td>
            <td class="NFCDetalhe_Item">2,00</td>
            <td class="NFCDetalhe_Item">CX</td>
            <td class="NFCDetalhe_Item">10,00</td>
            <td class="NFCDetalhe_Item">20,00</td>
          </tr>
        </table>
        <div>Data de Emissão: 05/12/2026</div>
      </body>
    </html>
    """
    nota = parsear_html_sefaz(html)
    assert nota.categoria_estabelecimento == "Farmácia"
    assert len(nota.itens) == 1
    assert nota.itens[0].descricao_bruta == "DIPIRONA 500MG"
    assert nota.valor_total == 20.0


def test_parser_detecta_bloqueio_captcha() -> None:
    with pytest.raises(SefazScrapingError, match="CAPTCHA") as exc_info:
        parsear_html_sefaz("<html><body>Verifique o reCAPTCHA: Não sou um robô</body></html>")
    assert "📄 Arquivo" in str(exc_info.value)


def test_parser_html_sefaz_rs_desktop_xslt_1_10_cp1252() -> None:
    html_xslt = """
    <html>
      <head><title>Consulta NFC-e - Receita Estadual RS</title></head>
      <body>
        <div>Versão XSLT: 1.10</div>
        <div class="NFCCabecalho_SubTitulo">SUPERMERCADO BOURBON IPIRANGA LTDA</div>
        <div class="NFCCabecalho_SubTitulo">CNPJ: 93.015.006/0001-13</div>
        <table>
          <tr>
            <th>Código</th>
            <th>Descrição</th>
            <th>Qtde</th>
            <th>Un</th>
            <th>Vl Unit</th>
            <th>Vl Total</th>
          </tr>
          <tr>
            <td>00123</td>
            <td>ARR T1 5KG TIO JOAO</td>
            <td>1,000</td>
            <td>PCT</td>
            <td>28,90</td>
            <td>28,90</td>
          </tr>
          <tr>
            <td>00456</td>
            <td>BROCOLIS NINJA UN</td>
            <td>2,000</td>
            <td>UN</td>
            <td>6,50</td>
            <td>13,00</td>
          </tr>
        </table>
        <table>
          <tr><td>Qtd. total de itens</td><td>2</td></tr>
          <tr><td>Valor total R$</td><td>41,90</td></tr>
        </table>
        <div>Data de Emissão: 14/12/2026 18:32:10</div>
        <div>Chave de acesso: 4326 1293 0150 0600 0113 6500 1000 1045 2110 0045 2118</div>
      </body>
    </html>
    """.encode("cp1252")

    nota = extrair_nota_de_arquivo(html_xslt, "consulta_sefaz_rs.html")
    assert nota.origem == "arquivo_html"
    assert nota.estabelecimento == "SUPERMERCADO BOURBON IPIRANGA LTDA"
    assert nota.categoria_estabelecimento == "Mercado"
    assert nota.data_compra == "2026-12-14"
    assert nota.chave_acesso == "43261293015006000113650010001045211000452118"
    assert nota.valor_total == 41.90
    assert len(nota.itens) == 2
    assert nota.itens[0].descricao_bruta == "ARR T1 5KG TIO JOAO"
    assert nota.itens[1].quantidade == 2.0


def test_parser_xml_oficial_nfce_e_pipeline_com_cache(tmp_path: Path) -> None:
    xml_nfce = """<?xml version="1.0" encoding="UTF-8"?>
    <nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
      <NFe xmlns="http://www.portalfiscal.inf.br/nfe">
        <infNFe Id="NFe43261293015006000113650010009998881000999888" versao="4.00">
          <ide>
            <dhEmi>2026-12-13T19:10:00-03:00</dhEmi>
          </ide>
          <emit>
            <xNome>COMPANHIA ZAFFARI COMERCIO E INDUSTRIA</xNome>
          </emit>
          <det nItem="1">
            <prod>
              <xProd>OVOS VERMELHOS DZ</xProd>
              <uCom>DZ</uCom>
              <qCom>2.0000</qCom>
              <vUnCom>11.50</vUnCom>
              <vProd>23.00</vProd>
            </prod>
          </det>
          <det nItem="2">
            <prod>
              <xProd>CABO USB-C TURBO 2M</xProd>
              <uCom>UN</uCom>
              <qCom>1.0000</qCom>
              <vUnCom>49.90</vUnCom>
              <vProd>49.90</vProd>
            </prod>
          </det>
          <total>
            <ICMSTot>
              <vNF>72.90</vNF>
            </ICMSTot>
          </total>
        </infNFe>
      </NFe>
    </nfeProc>
    """.encode("utf-8")

    nota = extrair_nota_de_arquivo(xml_nfce, "nfce_zaffari.xml")
    assert nota.origem == "arquivo_xml"
    assert nota.estabelecimento == "COMPANHIA ZAFFARI COMERCIO E INDUSTRIA"
    assert nota.categoria_estabelecimento == "Mercado"
    assert nota.data_compra == "2026-12-13"
    assert nota.chave_acesso == "43261293015006000113650010009998881000999888"
    assert nota.valor_total == 72.90
    assert len(nota.itens) == 2
    assert nota.itens[0].descricao_bruta == "OVOS VERMELHOS DZ"
    assert nota.itens[1].valor_total == 49.90

    # Verifica integração completa com o pipeline existente (cache + bloqueio de duplicidade)
    db = DatabaseManager(tmp_path / "xml_pipeline.db")
    cat = CategorizadorProdutos(db=db, usar_mock=True)
    res1 = cat.processar_nota(nota)
    res2 = cat.processar_nota(nota)
    assert not res1.duplicada and res1.itens_total == 2
    assert res2.duplicada
    assert len(db.listar_notas()) == 1


def test_parsear_xml_malformado_lanca_erro_amigavel() -> None:
    with pytest.raises(SefazScrapingError, match="XML malformado"):
        parsear_xml_nfce("<NFe><quebrado>")


def test_extrair_nota_da_url_segue_iframe_sefaz_mantendo_cookies_httpx() -> None:
    requisicoes: list[httpx.Request] = []
    chave = "43261293015006000113650010001045211000452199"
    url_inicial = f"https://www.sefaz.rs.gov.br/NFCE/NFCE-COM.aspx?p={chave}|2|1|1|abc"

    html_moldura = f"""
    <html>
      <body>
        <iframe id="iframeConteudo" src="SAT-WEB-NFE-NFC_1.aspx?p={chave}"></iframe>
      </body>
    </html>
    """
    html_conteudo_iframe = f"""
    <html>
      <body>
        <div>Versão XSLT: 1.10</div>
        <div class="NFCCabecalho_SubTitulo">COMPANHIA ZAFFARI COMERCIO</div>
        <table>
          <tr>
            <th>Código</th><th>Descrição</th><th>Qtde</th><th>Un</th><th>Vl Unit</th><th>Vl Total</th>
          </tr>
          <tr>
            <td>001</td><td>CAFE TORRADO 500G</td><td>1,000</td><td>UN</td><td>19,90</td><td>19,90</td>
          </tr>
        </table>
        <div>Valor total R$ 19,90</div>
        <div>Data de Emissão: 14/12/2026</div>
      </body>
    </html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        requisicoes.append(request)
        if "NFCE-COM.aspx" in str(request.url):
            return httpx.Response(
                200,
                text=html_moldura,
                headers={"Set-Cookie": "ASP.NET_SessionId=sessao_rs_123; Path=/"},
            )
        if "SAT-WEB-NFE-NFC_1.aspx" in str(request.url):
            assert "ASP.NET_SessionId=sessao_rs_123" in request.headers.get("cookie", "")
            assert request.headers.get("referer") == url_inicial
            return httpx.Response(200, text=html_conteudo_iframe)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport, follow_redirects=True) as client:
        nota = extrair_nota_da_url(url_inicial, http_client=client)

    assert len(requisicoes) == 2
    assert str(requisicoes[1].url) == f"https://www.sefaz.rs.gov.br/NFCE/SAT-WEB-NFE-NFC_1.aspx?p={chave}"
    assert nota.estabelecimento == "COMPANHIA ZAFFARI COMERCIO"
    assert nota.chave_acesso == chave
    assert nota.valor_total == 19.90
    assert len(nota.itens) == 1
    assert nota.itens[0].descricao_bruta == "CAFE TORRADO 500G"


def test_extrair_nota_da_url_segue_iframe_qrcode_url_absoluta() -> None:
    url_inicial = "https://www.sefaz.rs.gov.br/NFCE/NFCE-COM.aspx?p=43261200000000000000650010000007771000000777"
    url_iframe = "https://dfe-portal.svrs.rs.gov.br/Dfe/QrCodeNFce?p=43261200000000000000650010000007771000000777"

    html_moldura = f'<html><body><iframe src="{url_iframe}"></iframe></body></html>'
    html_svrs = """
    <div id="u20">SUPERMERCADO ASUN</div>
    <table id="tabResult">
      <tr>
        <td>
          <span class="txtTit">LEITE INTEGRAL 1L</span>
          <span class="Rqtd">Qtde.: 2</span>
          <span class="RUN">UN: UN</span>
          <span class="RvlUnit">Vl. Unit.: 4,50</span>
        </td>
        <td><span class="valor">9,00</span></td>
      </tr>
    </table>
    <div>Emissão: 14/12/2026</div>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == url_inicial:
            return httpx.Response(200, text=html_moldura)
        if str(request.url) == url_iframe:
            return httpx.Response(200, text=html_svrs)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
        nota = extrair_nota_da_url(url_inicial, http_client=client)

    assert nota.estabelecimento == "SUPERMERCADO ASUN"
    assert nota.valor_total == 9.00
    assert len(nota.itens) == 1


def test_arquivo_html_moldura_iframe_orienta_sat_web_nfe_nfc() -> None:
    html_moldura = """
    <html>
      <body>
        <iframe id="iframeConteudo" src="./Consulta_files/SAT-WEB-NFE-NFC_1.html"></iframe>
      </body>
    </html>
    """.encode("utf-8")

    with pytest.raises(SefazScrapingError) as exc_info:
        extrair_nota_de_arquivo(html_moldura, "Consulta.html")

    msg = str(exc_info.value)
    assert "SAT-WEB-NFE-NFC_1.html" in msg
    assert "_files" in msg


def test_url_permitida_para_curl_valida_dominios_sefaz_e_bloqueia_externos() -> None:
    assert url_permitida_para_curl("https://www.sefaz.rs.gov.br/NFCE/NFCE-COM.aspx?p=123")
    assert url_permitida_para_curl("http://nfce.fazenda.sp.gov.br/consulta")
    assert url_permitida_para_curl("https://dfe-portal.svrs.rs.gov.br/Dfe/QrCodeNFce?p=123")

    # Domínios externos, esquemas inválidos e tentativas de flag injection devem ser bloqueados
    assert not url_permitida_para_curl("https://evil.com/sefaz.rs.gov.br")
    assert not url_permitida_para_curl("https://google.com/search?q=nfce")
    assert not url_permitida_para_curl("file:///etc/passwd")
    assert not url_permitida_para_curl("-o /tmp/out.html")
    assert not url_permitida_para_curl("https://www.sefaz.rs.gov.br/NFCE\nmalicioso")


def test_criar_ssl_context_sefaz_usa_tls_1_2_com_verificacao() -> None:
    import ssl

    ctx = criar_ssl_context_sefaz()
    assert ctx.maximum_version == ssl.TLSVersion.TLSv1_2
    assert ctx.verify_mode == ssl.CERT_REQUIRED


def test_extrair_nota_da_url_tenta_https_e_fallback_curl_em_connection_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chave = "43261293015006000113650010001045211000452188"
    url_http = f"http://www.sefaz.rs.gov.br/NFCE/NFCE-COM.aspx?p={chave}|2|1|1|abc"

    urls_tentadas_httpx: list[str] = []
    chamadas_curl: list[dict] = []

    def handler_reset(request: httpx.Request) -> httpx.Response:
        urls_tentadas_httpx.append(str(request.url))
        raise ConnectionResetError("[WinError 10054] An existing connection was forcibly closed by the remote host")

    html_moldura = f'<html><body><iframe id="iframeConteudo" src="SAT-WEB-NFE-NFC_1.aspx?p={chave}"></iframe></body></html>'
    html_itens = """
    <html><body>
      <div>Versão XSLT: 1.10</div>
      <div class="NFCCabecalho_SubTitulo">SUPERMERCADO ZAFFARI RS</div>
      <table>
        <tr><th>Código</th><th>Descrição</th><th>Qtde</th><th>Un</th><th>Vl Unit</th><th>Vl Total</th></tr>
        <tr><td>001</td><td>BANANA PRATA KG</td><td>1,000</td><td>KG</td><td>7,50</td><td>7,50</td></tr>
      </table>
      <div>Valor total R$ 7,50</div>
      <div>Data de Emissão: 14/12/2026</div>
    </body></html>
    """

    def fake_subprocess_run(cmd, **kwargs):
        chamadas_curl.append(
            {
                "cmd": list(cmd),
                "shell": kwargs.get("shell"),
                "stdin": kwargs.get("stdin"),
                "timeout": kwargs.get("timeout"),
            }
        )
        url_chamada = cmd[-1]
        if "NFCE-COM.aspx" in url_chamada:
            return SimpleNamespace(returncode=0, stdout=html_moldura.encode("utf-8"), stderr=b"")
        if "SAT-WEB-NFE-NFC_1.aspx" in url_chamada:
            return SimpleNamespace(returncode=0, stdout=html_itens.encode("utf-8"), stderr=b"")
        return SimpleNamespace(returncode=22, stdout=b"", stderr=b"404")

    monkeypatch.setattr(subprocess, "run", fake_subprocess_run)

    with httpx.Client(transport=httpx.MockTransport(handler_reset), follow_redirects=True) as client:
        nota = extrair_nota_da_url(url_http, http_client=client)

    # Confirmou tentativa automática tanto em http:// quanto em https:// no httpx
    assert len(urls_tentadas_httpx) == 2
    assert urls_tentadas_httpx[0].startswith("http://")
    assert urls_tentadas_httpx[1].startswith("https://")

    # Confirmou fallback via curl (sem shell=True, com stdin=DEVNULL e timeouts rígidos!) seguindo o iframe
    assert len(chamadas_curl) == 2
    assert all(c["shell"] is False for c in chamadas_curl)
    assert all(c["stdin"] == subprocess.DEVNULL for c in chamadas_curl)
    assert all(c["timeout"] == 12 for c in chamadas_curl)
    assert "--connect-timeout" in chamadas_curl[0]["cmd"]
    assert "--max-time" in chamadas_curl[0]["cmd"]
    assert "--" in chamadas_curl[0]["cmd"]
    assert "SAT-WEB-NFE-NFC_1.aspx" in chamadas_curl[1]["cmd"][-1]

    assert nota.estabelecimento == "SUPERMERCADO ZAFFARI RS"
    assert nota.valor_total == 7.50
    assert nota.chave_acesso == chave


def test_extrair_nota_da_url_nao_chama_curl_para_dominio_nao_sefaz(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    curl_chamado = False

    def fake_run(*args, **kwargs):
        nonlocal curl_chamado
        curl_chamado = True
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    def handler_reset(request: httpx.Request) -> httpx.Response:
        raise ConnectionResetError("[WinError 10054] reset")

    monkeypatch.setattr(subprocess, "run", fake_run)

    with httpx.Client(transport=httpx.MockTransport(handler_reset), follow_redirects=True) as client:
        with pytest.raises(SefazScrapingError):
            extrair_nota_da_url("https://exemplo-externo.com/nota", http_client=client)

    assert curl_chamado is False


def test_notas_exemplo_embutidas_sao_validas() -> None:
    notas = obter_notas_exemplo()
    assert len(notas) == 5
    assert all(len(n.itens) > 0 for n in notas)
    chaves = [n.chave_acesso for n in notas]
    assert len(set(chaves)) == 5
