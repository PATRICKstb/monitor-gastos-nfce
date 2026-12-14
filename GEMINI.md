\# Especificação do Projeto — Monitor Inteligente de Gastos (NFC-e)



\## Objetivo

Construir uma aplicação completa em Python que lê o QR Code de notas fiscais (NFC-e / SEFAZ), extrai e categoriza os itens comprados usando IA, armazena o histórico em banco de dados e gera feedbacks visuais e textuais sobre a saúde \*\*financeira\*\* e \*\*biológica/nutricional\*\* das compras.



A tela principal deve destacar imediatamente o recorte de \*\*mercado (financeiro + nutricional)\*\*, mas a arquitetura de dados deve suportar gastos gerais (farmácia, lazer, casa, eletrônicos, higiene) com filtros no dashboard.



\## Stack Obrigatória

\- \*\*Linguagem:\*\* Python 3.10+

\- \*\*Interface \& Gráficos:\*\* Streamlit + Plotly (ou Altair)

\- \*\*Banco de Dados:\*\* SQLite (arquivo local único, sem servidor externo)

\- \*\*Validação \& Saída Estruturada da IA:\*\* Pydantic (JSON Schema estrito)

\- \*\*Leitura de QR Code e Extração:\*\* OpenCV / `pyzbar` (ou fallback robusto) + `requests` / `BeautifulSoup` para scraping da URL da SEFAZ-RS

\- \*\*Controle de Versão:\*\* Git desde o início do projeto



\## Arquitetura de IA em Duas Fases (Economia de Tokens e Precisão)

O sistema DEVE seguir este pipeline para reduzir custos de API e evitar alucinações matemáticas:



\### Fase 1: Ingestão, Cache e Categorização em Lote (Estática)

1\. \*\*Entrada flexível da NFC-e:\*\*

&#x20;  - Upload de foto/imagem do QR Code (ou captura via câmera no Streamlit).

&#x20;  - \*\*Planos B obrigatórios (para testes sem bloqueio da SEFAZ):\*\* campo para colar a URL da NFC-e manualmente e um botão para carregar notas fiscais de exemplo realistas (simulando compras de mercado + farmácia/lazer) embutidas no projeto.

2\. \*\*Tabela de Cache (`cache\_produtos`):\*\*

&#x20;  - Antes de enviar itens para a LLM, verificar se a descrição bruta/normalizada do cupom já existe no cache local.

&#x20;  - Itens encontrados no cache são categorizados com \*\*custo zero de tokens\*\*.

&#x20;  - Registrar métricas de \*cache hits\* vs. \*chamadas à API\* para exibir no dashboard a economia de tokens obtida.

3\. \*\*Categorização em Lote com Structured Outputs (Pydantic):\*\*

&#x20;  - Enviar apenas os itens inéditos da nota em uma \*\*única requisição\*\* (batching) para a LLM.

&#x20;  - Para cada item, a IA deve retornar estritamente:

&#x20;    - `nome\_limpo`: normalização da sigla truncada do cupom (ex: `ARR T1 5KG` -> `Arroz Tipo 1 5kg`).

&#x20;    - `categoria\_macro`: ex: `Alimentação`, `Farmácia`, `Higiene \& Limpeza`, `Lazer`, `Casa`, `Eletrônicos`, `Outros`.

&#x20;    - `subcategoria`: ex: `Hortifrúti`, `Grãos Básicos`, `Ultraprocessados`, `Bebidas Alcoólicas`, `Medicamentos`, `Delivery/Prontos`.

&#x20;    - `saude\_financeira` (int `1`, `2` ou `3`): `1` = Essencial/bom custo-benefício, `2` = Questionável/conveniência, `3` = Supérfluo.

&#x20;    - `saude\_biologica` (int `1`, `2`, `3` ou `null`): `1` = Benéfico/saudável/preventivo, `2` = Neutro/moderado, `3` = Prejudicial/ultraprocessado, `null` (`N/A`) = não se aplica (ex: cabo USB, lâmpada — nunca pode distorcer a média biológica).



\### Camada Determinística (Python / SQL — Custo Zero de Tokens)

\- \*\*Nenhuma conta matemática deve ser feita pela LLM.\*\*

\- Todo cálculo de totais, percentuais por categoria, média ponderada de Saúde Financeira e Saúde Biológica (ignorando valores `null`), evolução temporal e detecção de anomalias (gastos em delivery/restaurantes ou itens acima da média histórica) deve ser feito em Python/SQL.



\### Fase 2: Feedback Analítico da IA (Sobre Dados Agregados)

\- A IA analítica NÃO recebe listas brutas de centenas de itens.

\- Ela recebe apenas um \*\*JSON compacto agregado\*\* (totais por categoria, distribuição dos níveis 1/2/3 nos dois eixos, alertas de excesso detectados em código e top itens ofensores).

\- Gera um parecer objetivo, prático e acionável dividido em \*\*Saúde Financeira\*\* e \*\*Saúde Biológica/Nutricional\*\*.



\## Requisitos de Engenharia, Git e Entrega

\- Configurar `.gitignore` completo desde o primeiro commit (excluir `.venv/`, `\_\_pycache\_\_/`, `\*.pyc`, `.env`, bancos locais de teste sensíveis, arquivos temporários do sistema).

\- Usar variáveis de ambiente (`.env` + `.env.example`) para chaves de API. Nunca commitar chaves reais.

\- Criar testes automatizados básicos (`pytest`) validando: cache de produtos, cálculo determinístico (incluindo itens `null` em saúde biológica) e schema Pydantic.

\- Criar um `README.md` claro e completo contendo: objetivo, arquitetura (com diagrama Mermaid), conceitos de IA aplicados (batching, structured outputs, caching, separação determinístico vs. generativo), instruções de instalação/execução passo a passo e como gerar o `.zip` limpo sem arquivos temporários.

