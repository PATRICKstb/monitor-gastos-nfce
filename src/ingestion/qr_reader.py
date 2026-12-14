"""Leitura de QR Code de cupons fiscais NFC-e com redimensionamento automático e OpenCV."""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Optional, Tuple
from urllib.parse import urlparse

import cv2
import numpy as np
from PIL import Image, ImageOps

MAX_QR_IMAGE_DIMENSION = 1200
MAX_UPLOAD_SIZE_MB = 10
MAX_UPLOAD_SIZE_BYTES = MAX_UPLOAD_SIZE_MB * 1024 * 1024


@dataclass(frozen=True)
class QRReadResult:
    """Resultado estruturado da leitura de QR Code em imagem."""

    sucesso: bool
    conteudo: Optional[str] = None
    metodo: Optional[str] = None
    erro: Optional[str] = None
    dimensoes_originais: Optional[Tuple[int, int]] = None
    dimensoes_processadas: Optional[Tuple[int, int]] = None


def redimensionar_imagem_para_qr(
    imagem_pil: Image.Image,
    max_dimensao: int = MAX_QR_IMAGE_DIMENSION,
) -> Image.Image:
    """Redimensiona imagens grandes mantendo proporção para otimizar a detecção pelo OpenCV.

    Fotos de câmeras de celular (ex: 4000x3000px) costumam reduzir a taxa de acerto
    e aumentar a latência do detector de QR Code. Limitar o maior lado a 1200px
    melhora a consistência de leitura em cupons térmicos.
    """
    imagem_corrigida = ImageOps.exif_transpose(imagem_pil).convert("RGB")
    largura, altura = imagem_corrigida.size
    maior_lado = max(largura, altura)

    if maior_lado <= max_dimensao:
        return imagem_corrigida

    escala = max_dimensao / float(maior_lado)
    nova_largura = max(1, int(round(largura * escala)))
    nova_altura = max(1, int(round(altura * escala)))
    return imagem_corrigida.resize((nova_largura, nova_altura), Image.Resampling.LANCZOS)


def _decodificar_com_opencv(img_bgr: np.ndarray) -> Tuple[Optional[str], Optional[str]]:
    detector = cv2.QRCodeDetector()

    # 1. Tentativa direta na imagem redimensionada
    dado, _, _ = detector.detectAndDecode(img_bgr)
    if dado and dado.strip():
        return dado.strip(), "opencv_direto"

    # 2. Tentativa em escala de cinza com equalização local de contraste (CLAHE)
    cinza = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
    cinza_contrastado = clahe.apply(cinza)
    dado, _, _ = detector.detectAndDecode(cinza_contrastado)
    if dado and dado.strip():
        return dado.strip(), "opencv_clahe"

    # 3. Tentativa com limiarização de Otsu (ideal para papel térmico com baixo contraste)
    desfocada = cv2.GaussianBlur(cinza_contrastado, (3, 3), 0)
    _, otsu = cv2.threshold(desfocada, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    dado, _, _ = detector.detectAndDecode(otsu)
    if dado and dado.strip():
        return dado.strip(), "opencv_otsu"

    # 4. Tentativa com limiarização adaptativa (sombras/iluminação irregular)
    adaptativa = cv2.adaptiveThreshold(
        cinza,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        10,
    )
    dado, _, _ = detector.detectAndDecode(adaptativa)
    if dado and dado.strip():
        return dado.strip(), "opencv_adaptativa"

    return None, None


def _decodificar_com_pyzbar(img_rgb: np.ndarray) -> Tuple[Optional[str], Optional[str]]:
    """Fallback opcional com pyzbar caso a DLL nativa esteja disponível no sistema."""
    try:
        from pyzbar.pyzbar import decode as pyzbar_decode  # type: ignore
    except Exception:
        return None, None

    try:
        resultados = pyzbar_decode(img_rgb)
        for item in resultados:
            texto = item.data.decode("utf-8", errors="ignore").strip()
            if texto:
                return texto, "pyzbar_fallback"
    except Exception:
        return None, None
    return None, None


def validar_url_nfce(conteudo: str) -> bool:
    """Valida se o texto extraído do QR Code é uma URL HTTP/HTTPS bem formada."""
    parsed = urlparse((conteudo or "").strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def ler_qr_code_bytes(
    image_bytes: bytes,
    max_dimensao: int = MAX_QR_IMAGE_DIMENSION,
) -> QRReadResult:
    """Decodifica um QR Code a partir de bytes de imagem (upload ou câmera)."""
    if not image_bytes:
        return QRReadResult(sucesso=False, erro="Nenhuma imagem fornecida para leitura.")

    if len(image_bytes) > MAX_UPLOAD_SIZE_BYTES:
        tamanho_mb = len(image_bytes) / (1024 * 1024)
        return QRReadResult(
            sucesso=False,
            erro=(
                f"Arquivo muito grande ({tamanho_mb:.1f} MB). "
                f"O limite máximo permitido é de {MAX_UPLOAD_SIZE_MB} MB."
            ),
        )

    try:
        imagem_original = Image.open(io.BytesIO(image_bytes))
        dim_orig = imagem_original.size
        imagem_processada = redimensionar_imagem_para_qr(imagem_original, max_dimensao=max_dimensao)
        dim_proc = imagem_processada.size
    except Exception as exc:
        return QRReadResult(sucesso=False, erro=f"Não foi possível abrir a imagem enviada: {exc}")

    img_rgb = np.array(imagem_processada)
    img_bgr = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2BGR)

    conteudo, metodo = _decodificar_com_opencv(img_bgr)
    if not conteudo:
        conteudo, metodo = _decodificar_com_pyzbar(img_rgb)

    if not conteudo:
        return QRReadResult(
            sucesso=False,
            erro=(
                "Nenhum QR Code foi detectado na imagem. Tente aproximar o QR Code com boa iluminação, "
                "ou utilize o Plano B (colar a URL da NFC-e ou carregar notas de exemplo)."
            ),
            dimensoes_originais=dim_orig,
            dimensoes_processadas=dim_proc,
        )

    if not validar_url_nfce(conteudo):
        return QRReadResult(
            sucesso=False,
            conteudo=conteudo,
            metodo=metodo,
            erro=f"QR Code lido, mas o conteúdo não parece ser uma URL de NFC-e válida: '{conteudo[:120]}'",
            dimensoes_originais=dim_orig,
            dimensoes_processadas=dim_proc,
        )

    return QRReadResult(
        sucesso=True,
        conteudo=conteudo,
        metodo=metodo,
        dimensoes_originais=dim_orig,
        dimensoes_processadas=dim_proc,
    )
