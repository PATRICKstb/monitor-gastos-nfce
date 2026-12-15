"""Painel lateral de ingestão de NFC-e com progresso transparente etapa por etapa (`st.status`)."""

from __future__ import annotations

import logging
import traceback
from typing import List

import streamlit as st

from src.ai.categorizer import CategorizadorProdutos, ResultadoIngestaoNota
from src.ai.gemini_client import GeminiResilientError, sanitizar_texto_erro
from src.ingestion.qr_reader import ler_qr_code_bytes
from src.ingestion.sample_receipts import obter_mapa_notas_exemplo, obter_notas_exemplo
from src.ingestion.sefaz_scraper import SefazScrapingError, extrair_nota_da_url, extrair_nota_de_arquivo

logger = logging.getLogger(__name__)


def _exibir_erro_categorizacao(
    mensagem_amigavel: str,
    exc: Exception,
    api_key: str = "",
) -> None:
    """Registra traceback completo no terminal e exibe detalhes sanitizados (sem API key) na UI."""
    logger.exception("Erro ao categorizar nota")
    traceback.print_exc()

    st.error(mensagem_amigavel)

    detalhes_brutos = getattr(exc, "detalhes_tecnicos", "") or str(exc)
    detalhes_seguros = sanitizar_texto_erro(detalhes_brutos, api_key=api_key)
    with st.expander("Detalhes técnicos do erro", expanded=False):
        st.code(f"{type(exc).__name__}: {detalhes_seguros}", language="text")


def _exibir_feedback_ingestao(resultados: List[ResultadoIngestaoNota]) -> None:
    novos = [r for r in resultados if not r.duplicada]
    duplicados = [r for r in resultados if r.duplicada]

    if novos:
        total_itens = sum(r.itens_total for r in novos)
        total_hits = sum(r.cache_hits for r in novos)
        total_llm = sum(r.itens_enviados_llm for r in novos)
        fallbacks = sorted({r.modelo for r in novos if r.usou_fallback})
        extra_fb = f" • fallback: {', '.join(fallbacks)}" if fallbacks else ""
        st.sidebar.success(
            f"{len(novos)} nota(s) importada(s) ({total_itens} itens: "
            f"{total_hits} via cache, {total_llm} inéditos{extra_fb})."
        )
    if duplicados:
        st.sidebar.info(f"{len(duplicados)} nota(s) ignorada(s) por já existirem no histórico.")


def renderizar_painel_ingestao(categorizador: CategorizadorProdutos) -> bool:
    """Renderiza os canais de entrada de NFC-e na sidebar. Retorna True se houve nova ingestão."""
    st.sidebar.subheader("📥 Importar Nova NFC-e")
    houve_alteracao = False

    aba_qr, aba_url, aba_arq, aba_ex = st.sidebar.tabs(
        ["📷 QR Code", "🔗 URL", "📄 Arquivo", "📦 Exemplos"]
    )

    with aba_qr:
        st.caption("Envie uma foto ou capture pela câmera (redimensionamento automático até 1200px).")
        arquivo = st.file_uploader(
            "Foto do QR Code",
            type=["png", "jpg", "jpeg", "webp"],
            key="upload_qr_nfce",
            label_visibility="collapsed",
        )
        usar_camera = st.checkbox("Usar câmera do dispositivo", value=False, key="toggle_camera_qr")
        foto_camera = st.camera_input("Capturar QR Code", key="camera_qr_nfce") if usar_camera else None

        fonte_imagem = foto_camera if foto_camera is not None else arquivo
        if fonte_imagem is not None and st.button("Ler QR Code e Importar", width="stretch", type="primary"):
            erro_final = None
            erro_tipo = None
            with st.status("1/3 Decodificando QR Code...", expanded=True) as status:
                print("[IMPORT QR] 1/3 Decodificando QR Code...", flush=True)
                st.write("📷 **1/3** Decodificando QR Code...")
                leitura = ler_qr_code_bytes(fonte_imagem.getvalue())

                if not leitura.sucesso or not leitura.conteudo:
                    st.session_state.pop("ultimo_qr_lido", None)
                    status.update(label="Falha na leitura do QR Code", state="error")
                    erro_final = leitura.erro or "Falha na leitura do QR Code."
                    erro_tipo = "qr"
                else:
                    st.session_state["ultimo_qr_lido"] = {
                        "metodo": leitura.metodo,
                        "dim_orig": leitura.dimensoes_originais,
                        "dim_proc": leitura.dimensoes_processadas,
                        "url": leitura.conteudo,
                    }
                    print(f"[IMPORT QR] QR lido via {leitura.metodo}: {leitura.conteudo}", flush=True)
                    st.write(f"✅ QR lido via `{leitura.metodo}`.")

                    status.update(label="2/3 Consultando portal da SEFAZ...", state="running")
                    print("[IMPORT QR] 2/3 Consultando portal da SEFAZ...", flush=True)
                    st.write("🌐 **2/3** Consultando portal da SEFAZ...")

                    try:
                        nota = extrair_nota_da_url(leitura.conteudo, origem="qr_code")
                        print(
                            f"[IMPORT QR] SEFAZ OK: {nota.estabelecimento} ({len(nota.itens)} itens)",
                            flush=True,
                        )
                        st.write(f"✅ Nota obtida: **{nota.estabelecimento}** ({len(nota.itens)} itens).")

                        motor_txt = "Mock" if categorizador.usar_mock else f"Gemini ({categorizador.model})"
                        status.update(label="3/3 Categorizando itens com Gemini...", state="running")
                        print(f"[IMPORT QR] 3/3 Categorizando {len(nota.itens)} itens com {motor_txt}...", flush=True)
                        st.write(f"🤖 **3/3** Categorizando itens com {motor_txt}...")

                        res = categorizador.processar_nota(nota)
                        print(f"[IMPORT QR] Concluído: {res.mensagem}", flush=True)
                        status.update(label="✅ NFC-e importada com sucesso!", state="complete", expanded=False)
                        _exibir_feedback_ingestao([res])
                        houve_alteracao = not res.duplicada
                    except SefazScrapingError as exc:
                        print(f"[IMPORT QR] Erro SEFAZ: {exc}", flush=True)
                        status.update(label="Erro ao consultar a SEFAZ", state="error")
                        erro_final = exc
                        erro_tipo = "sefaz"
                    except GeminiResilientError as exc:
                        print(f"[IMPORT QR] Erro Gemini: {exc}", flush=True)
                        status.update(label="Erro na categorização com Gemini", state="error")
                        erro_final = exc
                        erro_tipo = "gemini"
                    except Exception as exc:
                        print(f"[IMPORT QR] Erro inesperado: {type(exc).__name__}: {exc}", flush=True)
                        status.update(label="Erro inesperado ao categorizar", state="error")
                        erro_final = exc
                        erro_tipo = "unexpected"

            if erro_tipo == "qr":
                st.error(str(erro_final))
            elif erro_tipo == "sefaz":
                st.error(str(erro_final))
            elif erro_tipo == "gemini" and isinstance(erro_final, Exception):
                _exibir_erro_categorizacao(str(erro_final), erro_final, api_key=categorizador.api_key)
            elif erro_tipo == "unexpected" and isinstance(erro_final, Exception):
                _exibir_erro_categorizacao(
                    "Falha inesperada ao categorizar a nota. "
                    "Tente novamente em instantes ou ative o Modo Demonstração (Mock).",
                    erro_final,
                    api_key=categorizador.api_key,
                )

        ultimo_qr = st.session_state.get("ultimo_qr_lido")
        if ultimo_qr:
            st.caption(
                f"QR lido via `{ultimo_qr['metodo']}` "
                f"({ultimo_qr['dim_orig']} → {ultimo_qr['dim_proc']})."
            )
            st.caption(f"🔗 URL decodificada: [Abrir consulta SEFAZ no navegador]({ultimo_qr['url']})")

    with aba_url:
        st.caption(
            "Cole a URL pública da consulta NFC-e (SEFAZ-RS / SVRS). "
            "Se o portal pedir CAPTCHA, salve a página no navegador (Ctrl+S → .html) e envie na aba 📄 Arquivo."
        )
        url_manual = st.text_input(
            "URL da NFC-e",
            placeholder="https://www.sefaz.rs.gov.br/NFCE/NFCE-COM.aspx?p=...",
            key="input_url_sefaz",
        )
        if st.button("Consultar URL e Importar", width="stretch", type="primary"):
            if not url_manual.strip():
                st.warning("Cole uma URL válida antes de consultar.")
            else:
                erro_final = None
                erro_tipo = None
                with st.status("1/2 Consultando portal da SEFAZ...", expanded=True) as status:
                    print(f"[IMPORT URL] 1/2 Consultando SEFAZ: {url_manual.strip()}", flush=True)
                    st.write("🌐 **1/2** Consultando portal da SEFAZ...")
                    try:
                        nota = extrair_nota_da_url(url_manual.strip(), origem="url")
                        st.write(f"✅ Nota obtida: **{nota.estabelecimento}** ({len(nota.itens)} itens).")

                        motor_txt = "Mock" if categorizador.usar_mock else f"Gemini ({categorizador.model})"
                        status.update(label="2/2 Categorizando itens com Gemini...", state="running")
                        print(f"[IMPORT URL] 2/2 Categorizando {len(nota.itens)} itens com {motor_txt}...", flush=True)
                        st.write(f"🤖 **2/2** Categorizando itens com {motor_txt}...")

                        res = categorizador.processar_nota(nota)
                        print(f"[IMPORT URL] Concluído: {res.mensagem}", flush=True)
                        status.update(label="✅ NFC-e importada com sucesso!", state="complete", expanded=False)
                        _exibir_feedback_ingestao([res])
                        houve_alteracao = not res.duplicada
                    except SefazScrapingError as exc:
                        status.update(label="Erro ao consultar a SEFAZ", state="error")
                        erro_final, erro_tipo = exc, "sefaz"
                    except GeminiResilientError as exc:
                        status.update(label="Erro na categorização com Gemini", state="error")
                        erro_final, erro_tipo = exc, "gemini"
                    except Exception as exc:
                        status.update(label="Erro inesperado ao processar URL", state="error")
                        erro_final, erro_tipo = exc, "unexpected"

                if erro_tipo == "sefaz":
                    st.error(str(erro_final))
                elif erro_tipo == "gemini" and isinstance(erro_final, Exception):
                    _exibir_erro_categorizacao(str(erro_final), erro_final, api_key=categorizador.api_key)
                elif erro_tipo == "unexpected" and isinstance(erro_final, Exception):
                    _exibir_erro_categorizacao(
                        "Falha inesperada ao processar a URL. "
                        "Tente novamente em instantes ou ative o Modo Demonstração (Mock).",
                        erro_final,
                        api_key=categorizador.api_key,
                    )

    with aba_arq:
        st.caption(
            "Fallback sem bloqueio da SEFAZ: envie a página salva como `.html`/`.htm` (Ctrl+S) "
            "ou o `.xml` oficial da NFC-e."
        )
        arquivo_nfce = st.file_uploader(
            "Arquivo NFC-e (.html, .htm ou .xml)",
            type=["html", "htm", "xml"],
            key="upload_arquivo_nfce",
            label_visibility="collapsed",
        )
        if arquivo_nfce is not None and st.button(
            "Importar Arquivo (.html / .xml)",
            width="stretch",
            type="primary",
            key="btn_importar_arquivo_nfce",
        ):
            erro_final = None
            erro_tipo = None
            with st.status("1/2 Lendo arquivo NFC-e...", expanded=True) as status:
                print(f"[IMPORT ARQ] 1/2 Lendo arquivo: {arquivo_nfce.name}", flush=True)
                st.write(f"📄 **1/2** Lendo arquivo `{arquivo_nfce.name}`...")
                try:
                    nota = extrair_nota_de_arquivo(arquivo_nfce.getvalue(), arquivo_nfce.name)
                    st.write(f"✅ Nota lida: **{nota.estabelecimento}** ({len(nota.itens)} itens).")

                    motor_txt = "Mock" if categorizador.usar_mock else f"Gemini ({categorizador.model})"
                    status.update(label="2/2 Categorizando itens com Gemini...", state="running")
                    print(f"[IMPORT ARQ] 2/2 Categorizando {len(nota.itens)} itens com {motor_txt}...", flush=True)
                    st.write(f"🤖 **2/2** Categorizando itens com {motor_txt}...")

                    res = categorizador.processar_nota(nota)
                    print(f"[IMPORT ARQ] Concluído: {res.mensagem}", flush=True)
                    status.update(label="✅ NFC-e importada com sucesso!", state="complete", expanded=False)
                    _exibir_feedback_ingestao([res])
                    houve_alteracao = not res.duplicada
                except SefazScrapingError as exc:
                    status.update(label="Erro ao ler o arquivo NFC-e", state="error")
                    erro_final, erro_tipo = exc, "sefaz"
                except GeminiResilientError as exc:
                    status.update(label="Erro na categorização com Gemini", state="error")
                    erro_final, erro_tipo = exc, "gemini"
                except Exception as exc:
                    status.update(label="Erro inesperado ao importar arquivo", state="error")
                    erro_final, erro_tipo = exc, "unexpected"

            if erro_tipo == "sefaz":
                st.error(str(erro_final))
            elif erro_tipo == "gemini" and isinstance(erro_final, Exception):
                _exibir_erro_categorizacao(str(erro_final), erro_final, api_key=categorizador.api_key)
            elif erro_tipo == "unexpected" and isinstance(erro_final, Exception):
                _exibir_erro_categorizacao(
                    "Falha inesperada ao importar o arquivo NFC-e. "
                    "Verifique o formato ou ative o Modo Demonstração (Mock).",
                    erro_final,
                    api_key=categorizador.api_key,
                )

    with aba_ex:
        st.caption("Plano B offline: carregue notas realistas para testar cache, gráficos e IA.")
        if st.button("Carregar Todas as 5 Notas Exemplo", width="stretch", type="primary", key="btn_load_all_samples"):
            with st.spinner("Processando 5 notas de exemplo (Fase 1 + Cache)..."):
                try:
                    resultados = [categorizador.processar_nota(n) for n in obter_notas_exemplo()]
                    _exibir_feedback_ingestao(resultados)
                    houve_alteracao = any(not r.duplicada for r in resultados)
                except GeminiResilientError as exc:
                    _exibir_erro_categorizacao(str(exc), exc, api_key=categorizador.api_key)
                except Exception as exc:
                    _exibir_erro_categorizacao(
                        "Falha inesperada ao processar as notas de exemplo. "
                        "Tente novamente em instantes ou ative o Modo Demonstração (Mock).",
                        exc,
                        api_key=categorizador.api_key,
                    )

        mapa_exemplos = obter_mapa_notas_exemplo()
        escolha = st.selectbox(
            "Ou importar 1 nota por vez (ideal para ver Cache Hits):",
            options=list(mapa_exemplos.keys()),
            key="select_single_sample",
        )
        if st.button("Importar Nota Selecionada", width="stretch", key="btn_load_one_sample"):
            with st.spinner("Processando nota selecionada..."):
                try:
                    res = categorizador.processar_nota(mapa_exemplos[escolha])
                    _exibir_feedback_ingestao([res])
                    houve_alteracao = not res.duplicada
                except GeminiResilientError as exc:
                    _exibir_erro_categorizacao(str(exc), exc, api_key=categorizador.api_key)
                except Exception as exc:
                    _exibir_erro_categorizacao(
                        "Falha inesperada ao importar a nota selecionada. "
                        "Tente novamente em instantes ou ative o Modo Demonstração (Mock).",
                        exc,
                        api_key=categorizador.api_key,
                    )

    return houve_alteracao
