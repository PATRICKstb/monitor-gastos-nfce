# 🧾 Monitor Inteligente de Gastos (NFC-e)

Desenvolvido com apoio de IA (Antigravity), com foco em arquitetura limpa, validação de dados e testes automatizados

Aplicação completa em Python para leitura de cupons fiscais eletrônicos (**NFC-e / SEFAZ-RS**), categorização automática de itens via **Google Gemini (`google-genai`)** com **Structured Outputs (Pydantic)**, armazenamento histórico local em **SQLite** e geração de feedbacks visuais e textuais sobre a **Saúde Financeira** e a **Saúde Biológica/Nutricional** das compras.

A tela principal destaca imediatamente o recorte de **Mercado (Financeiro + Nutricional)**, enquanto a arquitetura de dados suporta todos os gastos cotidianos (**Farmácia, Higiene & Limpeza, Lazer, Casa, Eletrônicos e Outros**) com **filtro global de período** e **cross-filtering múltiplo estilo Power BI (lógica E / AND)** com chips individuais removíveis **`✕`**.

---

## 🧠 Arquitetura em Duas Fases (Economia de Tokens e Zero Alucinações)

```mermaid
flowchart TD
    A["Entrada Flexível da NFC-e<br/>(📷 QR Code / Webcam • 🔗 URL SEFAZ-RS • 📄 .html/.xml • 📦 Exemplos)"] --> B["Ingestão Resiliente<br/>(zxing-cpp + OpenCV cascata • httpx TLS legado + iframe + curl • ElementTree XML)"]
    B --> C["Normalização & Higienização<br/>('ARR T1 5KG' → 'arr t1 5kg')"]
    C --> D{"Cache Semântico Local<br/>(SQLite: cache_produtos)"}
    D -- "Cache Hit (0 tokens)" --> F["Itens Classificados"]
    D -- "Cache Miss (apenas inéditos)" --> E["Fase 1: Gemini API em Lote Único<br/>(item_id + Pydantic JSON Schema)<br/>Timeout 18s • Retry enxuto • Fallback automático<br/>ou Modo Demonstração (Mock)"]
    E --> D2["Grava novos produtos em cache_produtos"]
    D2 --> F
    F --> G[("SQLite Local (data/gastos_nfce.db)<br/>notas | itens | cache_produtos | metricas_ia | feedbacks_ia")]
    G --> H["Camada Determinística (Python/SQL — 0 Tokens)<br/>Totais, Médias Ponderadas (ignora NULL),<br/>Acertos Positivos, Ofensores, Anomalias e Economia do Cache"]
    H --> I["Dashboard Interativo (Streamlit + Plotly)<br/>Filtro de Período + Cross-Filtering Múltiplo (AND)"]
    H --> J["JSON Compacto Agregado<br/>(ResumoAgregadoIA — sem listas brutas)"]
    J --> K["Fase 2: Gemini API Analítica<br/>(ou Modo Mock Analítico)"]
    K --> L["Parecer Executivo Prático:<br/>Saúde Financeira + Saúde Biológica"]
    L --> I
```

---

## 🛠️ Ferramentas Escolhidas e Justificativa

| Camada | Ferramenta | Por que foi escolhida |
|---|---|---|
| **Linguagem** | **Python 3.12** *(compatível 3.10+)* | Ecossistema maduro para visão computacional, dados, IA e testes automatizados. |
| **Interface & Gráficos** | **Streamlit + Plotly + Pandas** | Entrega rápida de dashboard interativo com suporte nativo a **cross-filtering (`on_select`, `selection_mode="points"`)** em barras horizontais, limite seguro de upload (`10 MB` em `.streamlit/config.toml`) e progresso em tempo real etapa por etapa (`st.status`). |
| **Leitura de QR Code** | **OpenCV (`opencv-python-headless`) + `zxing-cpp` + Pillow** | QR Codes de NFC-e são densos (URLs longas). O `zxing-cpp` atua como decodificador prioritário de alta precisão e o `cv2.QRCodeDetector` atua como fallback com cascata progressiva (original → CLAHE → sharpening + upscale 2x → binarização adaptativa → Otsu), limitando fotos grandes a `1200px` sem encolher webcams `640x480`. |
| **Extração SEFAZ-RS** | **`httpx` + BeautifulSoup4 (`lxml`) + `curl` nativo** | Mantém sessão/cookies via `httpx.Client` para seguir automaticamente o `<iframe id="iframeConteudo">` (`SAT-WEB-NFE-NFC` / `QrCodeNFce`), aplica `SSLContext` legado (`TLS 1.2 + @SECLEVEL=1 + OP_LEGACY_SERVER_CONNECT`) e upgrade `http:// → https://`, com timeouts rígidos e fallback seguro via `curl` do SO (`shell=False`, `stdin=DEVNULL`, validação estrita de domínios `.gov.br` da SEFAZ). |
| **Fallback Offline / Arquivo** | **`.html`/`.htm` (XSLT 1.10) + `.xml` (`xml.etree.ElementTree`) + 5 Notas Exemplo** | Caso o portal da SEFAZ exija login/CAPTCHA, o usuário pode salvar a página (`Ctrl+S` → `.html`, incluindo `SAT-WEB-NFE-NFC_1.html` na pasta `_files`) ou enviar o `.xml` oficial da NFC-e usando apenas a biblioteca padrão do Python, além das 5 notas realistas embutidas. |
| **Persistência** | **SQLite** | Banco relacional local em arquivo único (`data/gastos_nfce.db`), criado automaticamente ao iniciar o app, sem necessidade de servidor externo. |
| **Validação & Contratos** | **Pydantic v2** | Garante saída estrita em JSON Schema (`Structured Outputs`) na IA, normalização segura e validação de `saude_biologica = None` (`N/A`). |
| **IA Generativa** | **Google Gemini (`google-genai >= 3.8.0`)** | SDK oficial atual com Interactions API (`response_format` JSON Schema), controle explícito de timeout em milissegundos e telemetria real de tokens. |

---

## 🤖 Conceitos de IA Aplicados

1. **Arquitetura em Duas Fases para Economia de Tokens:**
   - **Fase 1 (Categorização em Lote + Cache/Deduplicação):** antes de chamar a LLM, o sistema consulta `cache_produtos` no SQLite. Itens já conhecidos são resolvidos com **custo zero de tokens** (*cache hits*). Apenas os itens inéditos da nota (deduplicados e higienizados) são enviados em **uma única chamada** (*batching*) numerados por `item_id` para pareamento tolerante a variações de acento/espaços.
   - **Fase 2 (Parecer Executivo sobre Dados Agregados):** a IA analítica **nunca** recebe listas brutas de centenas de itens; ela recebe exclusivamente o JSON compacto `ResumoAgregadoIA` já calculado em Python/SQL e gera um parecer prático dividido em **Saúde Financeira** e **Saúde Biológica/Nutricional**.
2. **Camada Determinística (0 Tokens):**
   - **Nenhuma conta matemática é delegada à LLM.** Totais, percentuais, evolução temporal e médias ponderadas por valor gasto são calculados em Python/SQL.
   - Itens não biológicos (ex.: cabo USB, lâmpada, detergente, escova de cabelo) recebem `saude_biologica = NULL` e são **estritamente excluídos** da média nutricional.
   - Regras determinísticas geram o **Diagnóstico Determinístico — Acertos & Pontos de Atenção (0 Tokens)**, destacando tanto **onde o usuário acertou** (Essenciais ≥ 60%, Supérfluos < 20%, Benéficos ≥ 50%, Ultraprocessados < 20% + Top Acertos Nível 1) quanto **pontos de atenção** (excesso de supérfluos, ultraprocessados, delivery, alta histórica de preço ≥ 25% + Top Ofensores Nível 3).
3. **Validação de Saída Estruturada (Pydantic):**
   - Contratos `LoteCategorizacaoResponse` e `ParecerAnaliticoIA` validam tipos, categorias macro, escalas `1 / 2 / 3` e `null`, evitando alucinações estruturais.
4. **Resiliência de Produção (Timeout, Retry e Fallback):**
   - Cliente `google-genai` configurado com timeout rígido de **18.000 ms** e `retry_options={"attempts": 1}` (desativando retries internos ocultos do SDK), combinado a **1 retry curto (`1.5s`)**, **fallback automático entre até 2 modelos Gemini** (`gemini-4-hydrogen → gemini-3.5-flash-lite`), orçamento máximo de **30s**, seletor discreto de modelo na sidebar e logs/detalhes técnicos sanitizados (nunca expondo `GEMINI_API_KEY`).
5. **Modo Demonstração (Mock) Offline:**
   - Permite avaliar toda a interface, gráficos, cross-filtering, cache e parecer analítico imediatamente mesmo sem configurar uma `GEMINI_API_KEY`.

---

## 📁 Estrutura do Projeto

```text
monitor-gastos-nfce/
├── app.py                         # Dashboard Streamlit com filtro de período e cross-filtering (AND)
├── README.md                      # Documentação completa
├── requirements.txt               # Dependências Python
├── .env.example                   # Modelo seguro de variáveis de ambiente
├── .gitignore                     # Exclusão de .venv, .env, caches e bancos .db
├── .streamlit/
│   └── config.toml                # Limite de upload (10 MB) e configuração do servidor
├── data/
│   └── .gitkeep                   # Diretório onde o SQLite local é criado automaticamente
├── scripts/
│   └── gerar_zip_limpo.ps1        # Empacotamento .zip limpo preservando .git/
├── src/
│   ├── config.py                  # Carregamento de .env, modelos e constantes de timeout/retry
│   ├── models/schemas.py          # Schemas Pydantic (Fase 1, Fase 2, Alertas, Acertos, Agregados)
│   ├── database/db.py             # SQLite: notas, itens, cache_produtos, metricas_ia, feedbacks_ia
│   ├── ingestion/
│   │   ├── qr_reader.py           # Cascata zxing-cpp + OpenCV (CLAHE, sharpen, upscale 2x, Otsu)
│   │   ├── sefaz_scraper.py       # httpx + SSL legado + iframe + curl fallback + HTML XSLT 1.10 + XML
│   │   └── sample_receipts.py     # 5 notas fiscais realistas embutidas (Plano B offline)
│   ├── ai/
│   │   ├── gemini_client.py       # Timeout rígido, retry enxuto, fallback de modelos e sanitização
│   │   ├── categorizer.py         # Fase 1: Cache + Batching por item_id + Mock semântico
│   │   └── advisor.py             # Fase 2: Parecer sobre JSON compacto + Mock analítico
│   ├── analytics/metrics.py       # Camada determinística (médias, período, cross-filter, acertos/alertas)
│   └── ui/
│       ├── components.py          # Gráficos Plotly clicáveis, cards de diagnóstico e tabelas BRL
│       └── ingestion_panel.py     # 4 abas (QR Code, URL, Arquivo .html/.xml, Exemplos) + st.status
└── tests/
    ├── test_schemas.py            # Validação estrita Pydantic e saude_biologica=None
    ├── test_cache.py              # Cache hits, batching único e bloqueio de duplicidade
    ├── test_analytics.py          # Médias ponderadas (sem NULL), período, cross-filter e acertos
    ├── test_ingestion.py          # QR degradado, iframe httpx, SSL/curl fallback, HTML XSLT e XML
    └── test_ai_resilience.py      # Timeout ms, retry/fallback 503/429, item_id e sanitização de chave
```

---

## 🚀 Como Instalar e Rodar

### 1. Criar e ativar o ambiente virtual (`.venv`)

**Windows (PowerShell):**
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Linux / macOS:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configurar variáveis de ambiente (`.env`)

Copie o modelo `.env.example` para `.env`:
```powershell
Copy-Item .env.example .env
```

Edite `.env` e adicione sua chave do [Google AI Studio](https://aistudio.google.com/apikey):
```dotenv
GEMINI_API_KEY=sua_chave_aqui
GEMINI_MODEL=gemini-4-hydrogen
GEMINI_FALLBACK_MODELS=gemini-3.5-flash-lite
DATABASE_PATH=data/gastos_nfce.db
```

> **Sem chave de API?** Deixe `GEMINI_API_KEY` vazio (ou ative **Modo Demonstração (Mock)** na barra lateral) para explorar toda a aplicação offline sem gastar tokens. Você também pode informar a chave apenas em sessão pela barra lateral sem salvá-la em disco.

### 3. Executar a aplicação

```powershell
streamlit run app.py
```

Abra o endereço exibido no terminal (padrão: `http://localhost:8501`). O banco SQLite `data/gastos_nfce.db` é criado automaticamente na primeira execução.

### 4. Executar os testes automatizados

```powershell
pytest -v
```

A suíte conta com **46 testes automatizados** cobrindo schemas Pydantic, cache de produtos, camada determinística (incluindo exclusão de `NULL`, filtro de período, cross-filtering e destaques positivos), leitura de QR Code degradado, scraper SEFAZ-RS (iframe, SSL legado, fallback `curl`, HTML XSLT 1.10 e XML) e resiliência da API Gemini.

---

## 📦 Como Gerar o `.zip` Limpo para Entrega

Para gerar o arquivo `monitor-gastos-nfce-entrega.zip` na pasta pai — **mantendo `.git/`** (histórico de commits) e **excluindo** `.venv/`, `__pycache__/`, `.pytest_cache/`, `.env`, `*.db`, `*.log` e arquivos temporários do sistema:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\gerar_zip_limpo.ps1
```
