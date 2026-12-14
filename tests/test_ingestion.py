"""Testes do módulo de ingestão (redimensionamento QR, parser SEFAZ-RS e notas de exemplo)."""

from __future__ import annotations

import pytest
from PIL import Image

from src.ingestion.qr_reader import (
    MAX_QR_IMAGE_DIMENSION,
    MAX_UPLOAD_SIZE_BYTES,
    ler_qr_code_bytes,
    redimensionar_imagem_para_qr,
)
from src.ingestion.sample_receipts import obter_notas_exemplo
from src.ingestion.sefaz_scraper import SefazScrapingError, parsear_html_sefaz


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
    with pytest.raises(SefazScrapingError, match="CAPTCHA"):
        parsear_html_sefaz("<html><body>Verifique o reCAPTCHA: Não sou um robô</body></html>")


def test_notas_exemplo_embutidas_sao_validas() -> None:
    notas = obter_notas_exemplo()
    assert len(notas) == 5
    assert all(len(n.itens) > 0 for n in notas)
    chaves = [n.chave_acesso for n in notas]
    assert len(set(chaves)) == 5
