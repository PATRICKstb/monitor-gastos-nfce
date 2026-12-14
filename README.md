# 🧾 Monitor Inteligente de Gastos (NFC-e)

Aplicação completa em Python para leitura de cupons fiscais eletrônicos (**NFC-e / SEFAZ-RS**), categorização inteligente de produtos com **Google Gemini (`google-genai`)** e **Pydantic Structured Outputs**, armazenamento histórico em **SQLite** e geração de diagnósticos visuais e textuais sobre a **Saúde Financeira** e a **Saúde Biológica/Nutricional** das compras.

A tela principal destaca imediatamente o recorte de **Mercado (Financeiro + Nutricional)**, enquanto a arquitetura de dados suporta todos os gastos do dia a dia (**Farmácia, Higiene & Limpeza, Lazer, Casa, Eletrônicos e Outros**) com filtros dinâmicos no dashboard.

---

## 🧠 Arquitetura de IA em Duas Fases (Economia de Tokens e Zero Alucinações)

```mermaid
flowchart TD
    A["Entrada da NFC-e<br/>(Foto QR / Câmera / URL SEFAZ-RS / Exemplos)"] --> B["Ingestão<br/>(Redimensionamento 1200px + OpenCV QR + Scraper SEFAZ-RS)"]
    B --> C["Normalização das Siglas do Cupom<br/>('ARR T1 5KG' → 'arr t1 5kg')"]
    C --> D{"Consulta ao Cache Local<br/>(SQLite: cache_produtos)"}
    D -- "Cache Hit (0 tokens)" --> F["Itens Classificados"]
    D -- "Cache Miss (apenas inéditos)" --> E["Fase 1: Gemini API em Lote Único<br/>(Structured Output Pydantic)<br/>ou Modo Demonstração (Mock)"]
    E --> D2["Persiste novos produtos em cache_produtos"]
    D2 --> F
    F --> G[("SQLite Local<br/>notas | itens | cache_produtos | metricas_ia | feedbacks_ia")]
    G --> H["Camada Determinística (Python/SQL — 0 Tokens)<br/>Totais, Médias Ponderadas (ignora NULL),<br/>Evolução Temporal, Anomalias e Economia do Cache"]
    H --> I["Dashboard Interativo<br/>(Streamlit + Plotly)"]
    H --> J["JSON Compacto Agregado<br/>(sem listas brutas de itens)"]
    J --> K["Fase 2: Gemini API Analítica<br/>(ou Modo Mock Analítico)"]
    K --> L["Parecer Prático:<br/>Saúde Financeira + Saúde Biológica"]
    L --> I
```

### Conceitos de Engenharia de IA Aplicados

1. **Caching Semântico Local (`cache_produtos`)**: antes de acionar a LLM, cada descrição normalizada do cupom é consultada no SQLite. Produtos já conhecidos são classificados instantaneamente com **custo zero de tokens**, e o dashboard contabiliza *cache hits*, taxa de reaproveitamento e tokens economizados.
2. **Batching (Categorização em Lote)**: apenas os itens inéditos da nota são enviados em **uma única requisição** para o Gemini, evitando o custo e a latência de dezenas de chamadas individuais por cupom.
3. **Structured Outputs com Pydantic (`response_format`)**: a resposta da API Gemini (`google-genai`, Interactions API) é restrita por JSON Schema gerado diretamente dos modelos Pydantic (`LoteCategorizacaoResponse` e `ParecerAnaliticoIA`), garantindo campos válidos (`1`, `2`, `3` e `null` para itens não biológicos).
4. **Separação Estrita entre Determinístico vs. Generativo**:
   - **Python / SQL (0 tokens):** realiza 100% da matemática — somas, percentuais, médias ponderadas por valor gasto (excluindo estritamente `saude_biologica = NULL` para que itens como *Cabo USB* ou *Lâmpada LED* nunca distorçam a nota nutricional) e detecção de anomalias (excesso de supérfluos, ultraprocessados, delivery e alta histórica de preço unitário).
   - **Fase 2 Generativa (sobre JSON compacto):** a IA analítica nunca recebe listas brutas de centenas de itens; ela recebe apenas o objeto `ResumoAgregadoIA` compacto para produzir um parecer prático e acionável.
5. **Resiliência e Modo Demonstração (Fallback/Mock)**: possui Planos B completos tanto para ingestão (colar URL manualmente + 5 notas fiscais realistas embutidas) quanto para IA (opera em Modo Mock caso `GEMINI_API_KEY` não esteja configurada, permitindo avaliar toda a interface imediatamente).

---

## 🛠️ Stack Tecnológica

- **Linguagem:** Python 3.12 (compatível com Python 3.10+)
- **Interface & Gráficos:** Streamlit + Plotly + Pandas
- **Banco de Dados:** SQLite local (arquivo único em `data/gastos_nfce.db`)
- **IA & Validação:** Google Gemini API (`google-genai >= 3.8.0`, modelo padrão `gemini-4-hydrogen`) + Pydantic v2
- **Ingestão NFC-e:** OpenCV (`cv2.QRCodeDetector` com redimensionamento automático até 1200px e pré-processamento CLAHE/Otsu) + Pillow + Requests + BeautifulSoup4 (`lxml`)
- **Testes:** `pytest`

---

## 📁 Estrutura do Projeto

```text
monitor-gastos-nfce/
├── app.py                        # Dashboard principal em Streamlit
├── GEMINI.md                     # Especificação original do projeto
├── README.md                     # Documentação completa
├── requirements.txt              # Dependências Python
├── .env.example                  # Modelo seguro de variáveis de ambiente
├── .gitignore                    # Proteção de .venv, .env, caches e bancos .db
├── data/
│   └── .gitkeep                  # Diretório do banco SQLite local
├── scripts/
│   └── gerar_zip_limpo.ps1       # Gera .zip limpo preservando o histórico .git
├── src/
│   ├── config.py                 # Carregamento de variáveis de ambiente (.env)
│   ├── models/schemas.py         # Schemas Pydantic (Fase 1, Fase 2, Agregados)
│   ├── database/db.py            # SQLite: notas, itens, cache_produtos, metricas_ia
│   ├── ingestion/
│   │   ├── qr_reader.py          # Leitor de QR Code com redimensionamento max 1200px
│   │   ├── sefaz_scraper.py      # Scraper/parser resiliente para SEFAZ-RS / SVRS
│   │   └── sample_receipts.py    # 5 notas fiscais realistas embutidas (Plano B)
│   ├── ai/
│   │   ├── categorizer.py        # Fase 1: Cache + Batching Gemini / Fallback Mock
│   │   └── advisor.py            # Fase 2: Parecer analítico sobre JSON agregado
│   ├── analytics/metrics.py      # Camada determinística (médias ponderadas, anomalias)
│   └── ui/
│       ├── components.py         # Gráficos Plotly e cards visuais
│       └── ingestion_panel.py    # Painel de entrada (QR, Câmera, URL, Exemplos)
└── tests/
    ├── test_schemas.py           # Validação Pydantic (incl. saude_biologica=None)
    ├── test_cache.py             # Cache hits, batching único e anti-duplicidade
    ├── test_analytics.py         # Médias ponderadas, exclusão de NULL e alertas
    └── test_ingestion.py         # Redimensionamento QR, parser SEFAZ-RS e exemplos
```

---

## 🚀 Instalação e Execução Passo a Passo

### 1. Criar e ativar o ambiente virtual (Windows PowerShell)

```powershell
# Criar ambiente virtual com Python 3.12 (ou 3.10+)
py -3.12 -m venv .venv

# Ativar o ambiente virtual
.\.venv\Scripts\Activate.ps1

# Instalar dependências
pip install -r requirements.txt
```

*(Em Linux/macOS: `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt`)*

### 2. Configurar variáveis de ambiente (`.env`)

```powershell
Copy-Item .env.example .env
```

Abra o arquivo `.env` e informe sua chave gratuita do [Google AI Studio](https://aistudio.google.com/apikey):

```dotenv
GEMINI_API_KEY=sua_chave_aqui
GEMINI_MODEL=gemini-4-hydrogen
DATABASE_PATH=data/gastos_nfce.db
```

> **Sem chave de API?** Sem problema! Se `GEMINI_API_KEY` ficar vazio (ou se o botão **Modo Demonstração** estiver ativado na barra lateral), a aplicação funciona integralmente em **Modo Mock** para avaliação imediata de todos os recursos. Você também pode colar uma chave temporária diretamente na barra lateral sem gravar no disco.

### 3. Executar o Dashboard Streamlit

```powershell
.\.venv\Scripts\streamlit.exe run app.py
```

Acesse o endereço exibido no terminal (normalmente `http://localhost:8501`).

---

## 🧪 Executar os Testes Automatizados

```powershell
.\.venv\Scripts\pytest.exe -v
```

A suíte valida automaticamente:
- Contratos estritos **Pydantic** (incluindo `saude_biologica = None` / `"N/A"`).
- Funcionamento do **`cache_produtos`** (batching em 1 chamada para inéditos + reutilização com 0 tokens em compras repetidas).
- Cálculos determinísticos e prova matemática de que itens `NULL` (como cabo USB e lâmpada) **não distorcem** a média biológica.
- Redimensionamento automático de imagens de QR Code (máx. 1200px) e parser HTML da SEFAZ-RS.

---

## 📦 Como Gerar o `.zip` Limpo para Entrega (Preservando o Histórico Git)

Para gerar um pacote `.zip` pronto para entrega — **preservando a pasta `.git/`** (para que o avaliador possa inspecionar todos os commits via `git log`) e **excluindo automaticamente** `.venv/`, `.env`, `__pycache__/`, `.pytest_cache/` e arquivos `.db`:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\gerar_zip_limpo.ps1
```

O arquivo `monitor-gastos-nfce-entrega.zip` será criado na raiz do projeto (e já está ignorado pelo `.gitignore` para não sujar o repositório).
