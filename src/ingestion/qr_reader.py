"""Leitura robusta de QR Code de NFC-e com cascata progressiva (zxing-cpp prioritário + OpenCV fallback)."""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Iterator, List, Optional, Tuple
from urllib.parse import urlparse

import cv2
import numpy as np
from PIL import Image, ImageOps

try:
    import zxingcpp  # type: ignore
except ImportError:  # pragma: no cover - fallback seguro caso zxing-cpp não esteja instalado
    zxingcpp = None

MAX_QR_IMAGE_DIMENSION = 1200
MAX_UPSCALE_DIMENSION = 2400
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
    """Reduz apenas imagens maiores que `max_dimensao` mantendo a proporção.

    Nunca encolhe imagens pequenas vindas da webcam (ex: 640x480 permanece 640x480).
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


def _aplicar_sharpen(cinza: np.ndarray) -> np.ndarray:
    """Aplica filtro unsharp mask suave para realçar bordas dos módulos do QR Code."""
    desfocada = cv2.GaussianBlur(cinza, (0, 0), sigmaX=1.2)
    return cv2.addWeighted(cinza, 1.65, desfocada, -0.65, 0)


def _aplicar_upscale_2x(img: np.ndarray) -> np.ndarray:
    """Amplia 2x imagens de baixa resolução (ex: webcam 640x480 -> 1280x960) respeitando um teto seguro."""
    altura, largura = img.shape[:2]
    maior_lado = max(altura, largura)
    if maior_lado >= MAX_UPSCALE_DIMENSION:
        return img
    escala = min(2.0, MAX_UPSCALE_DIMENSION / float(maior_lado))
    nova_largura = max(1, int(round(largura * escala)))
    nova_altura = max(1, int(round(altura * escala)))
    return cv2.resize(img, (nova_largura, nova_altura), interpolation=cv2.INTER_CUBIC)


def _gerar_variantes_preprocessamento(img_bgr: np.ndarray) -> Iterator[Tuple[str, np.ndarray]]:
    """Gera variantes progressivas (da mais rápida à mais agressiva) sob demanda."""
    # 1. Original (mais rápida)
    yield "original", img_bgr

    # 2. Escala de cinzentos + melhoria de contraste local (CLAHE)
    cinza = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
    cinza_clahe = clahe.apply(cinza)
    yield "clahe", cinza_clahe

    # 3. Aumento de nitidez (sharpening) + redimensionamento 2x (upscale) para QR Codes densos de webcam
    nitida = _aplicar_sharpen(cinza_clahe)
    nitida_2x = _aplicar_upscale_2x(nitida)
    yield "sharpen_upscale_2x", nitida_2x

    # 4. Binarização adaptativa (compensação de sombras e iluminação desigual)
    adaptativa = cv2.adaptiveThreshold(
        nitida_2x,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        35,
        8,
    )
    yield "adaptativa", adaptativa

    # 5. Limiarização de Otsu (papel térmico desbotado / baixo contraste)
    suave = cv2.GaussianBlur(nitida_2x, (3, 3), 0)
    _, otsu = cv2.threshold(suave, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    yield "otsu", otsu


def _decodificar_com_zxing(img: np.ndarray) -> List[str]:
    """Decodificador prioritário usando `zxing-cpp` (excelente em QR Codes densos de NFC-e)."""
    if zxingcpp is None:
        return []

    kwargs = {
        "formats": zxingcpp.BarcodeFormat.QRCode,
        "try_rotate": True,
        "try_downscale": True,
        "try_invert": True,
    }
    try:
        resultados = zxingcpp.read_barcodes(img, try_denoise=True, **kwargs)
    except TypeError:
        # Compatibilidade com versões 2.2.x que ainda não possuem `try_denoise`
        resultados = zxingcpp.read_barcodes(img, **kwargs)
    except Exception:
        return []

    return [r.text.strip() for r in resultados if getattr(r, "text", None) and r.text.strip()]


def _decodificar_com_opencv(img: np.ndarray, detector: cv2.QRCodeDetector) -> List[str]:
    """Fallback nativo com OpenCV (`detectAndDecode` + `detectAndDecodeCurved` quando disponível)."""
    encontrados: List[str] = []
    try:
        dado, _, _ = detector.detectAndDecode(img)
        if dado and dado.strip():
            encontrados.append(dado.strip())
    except Exception:
        pass

    if not encontrados and hasattr(detector, "detectAndDecodeCurved"):
        try:
            dado, _, _ = detector.detectAndDecodeCurved(img)
            if dado and dado.strip():
                encontrados.append(dado.strip())
        except Exception:
            pass

    return encontrados


def _decodificar_com_pyzbar(img_rgb: np.ndarray) -> List[str]:
    """Fallback opcional com pyzbar caso a DLL nativa esteja disponível no sistema."""
    try:
        from pyzbar.pyzbar import decode as pyzbar_decode  # type: ignore
    except Exception:
        return []

    try:
        resultados = pyzbar_decode(img_rgb)
        textos: List[str] = []
        for item in resultados:
            texto = item.data.decode("utf-8", errors="ignore").strip()
            if texto:
                textos.append(texto)
        return textos
    except Exception:
        return []


def validar_url_nfce(conteudo: str) -> bool:
    """Valida se o texto extraído do QR Code é uma URL HTTP/HTTPS bem formada."""
    parsed = urlparse((conteudo or "").strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def ler_qr_code_bytes(
    image_bytes: bytes,
    max_dimensao: int = MAX_QR_IMAGE_DIMENSION,
) -> QRReadResult:
    """Decodifica um QR Code em cascata (zxing-cpp → OpenCV → pyzbar) com pré-processamento progressivo."""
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

    ultimo_nao_url: Optional[Tuple[str, str]] = None
    variantes_cache: List[Tuple[str, np.ndarray]] = []

    # 1. Cascata prioritária: zxing-cpp (do mais rápido ao mais agressivo)
    if zxingcpp is not None:
        for nome_var, img_var in _gerar_variantes_preprocessamento(img_bgr):
            variantes_cache.append((nome_var, img_var))
            for texto in _decodificar_com_zxing(img_var):
                metodo = f"zxing_{nome_var}"
                if validar_url_nfce(texto):
                    return QRReadResult(
                        sucesso=True,
                        conteudo=texto,
                        metodo=metodo,
                        dimensoes_originais=dim_orig,
                        dimensoes_processadas=dim_proc,
                    )
                if ultimo_nao_url is None:
                    ultimo_nao_url = (texto, metodo)

    # 2. Fallback progressivo: cv2.QRCodeDetector nas mesmas variantes pré-processadas
    detector_cv2 = cv2.QRCodeDetector()
    iter_variantes = variantes_cache if variantes_cache else list(_gerar_variantes_preprocessamento(img_bgr))
    for nome_var, img_var in iter_variantes:
        for texto in _decodificar_com_opencv(img_var, detector_cv2):
            metodo = f"opencv_{nome_var}"
            if validar_url_nfce(texto):
                return QRReadResult(
                    sucesso=True,
                    conteudo=texto,
                    metodo=metodo,
                    dimensoes_originais=dim_orig,
                    dimensoes_processadas=dim_proc,
                )
            if ultimo_nao_url is None:
                ultimo_nao_url = (texto, metodo)

    # 3. Último fallback opcional: pyzbar
    for texto in _decodificar_com_pyzbar(img_rgb):
        if validar_url_nfce(texto):
            return QRReadResult(
                sucesso=True,
                conteudo=texto,
                metodo="pyzbar_fallback",
                dimensoes_originais=dim_orig,
                dimensoes_processadas=dim_proc,
            )
        if ultimo_nao_url is None:
            ultimo_nao_url = (texto, "pyzbar_fallback")

    if ultimo_nao_url is not None:
        conteudo_invalido, metodo_invalido = ultimo_nao_url
        return QRReadResult(
            sucesso=False,
            conteudo=conteudo_invalido,
            metodo=metodo_invalido,
            erro=f"QR Code lido, mas o conteúdo não parece ser uma URL de NFC-e válida: '{conteudo_invalido[:120]}'",
            dimensoes_originais=dim_orig,
            dimensoes_processadas=dim_proc,
        )

    return QRReadResult(
        sucesso=False,
        erro=(
            "Nenhum QR Code foi detectado na imagem. Tente aproximar o QR Code com boa iluminação, "
            "ou utilize o Plano B (colar a URL da NFC-e, enviar o arquivo .html/.xml ou carregar notas de exemplo)."
        ),
        dimensoes_originais=dim_orig,
        dimensoes_processadas=dim_proc,
    )
