"""Camada de persistência SQLite para notas, itens, cache de produtos e métricas de IA."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from src.models.schemas import ItemCategorizado, NotaExtraida, ParecerAnaliticoIA

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS notas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chave_acesso TEXT UNIQUE,
    url_origem TEXT,
    estabelecimento TEXT NOT NULL,
    categoria_estabelecimento TEXT NOT NULL DEFAULT 'Mercado',
    data_compra TEXT NOT NULL,
    valor_total REAL NOT NULL,
    origem TEXT NOT NULL DEFAULT 'exemplo',
    criado_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS itens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nota_id INTEGER NOT NULL,
    descricao_bruta TEXT NOT NULL,
    descricao_normalizada TEXT NOT NULL,
    quantidade REAL NOT NULL DEFAULT 1.0,
    unidade TEXT NOT NULL DEFAULT 'UN',
    valor_unitario REAL NOT NULL DEFAULT 0.0,
    valor_total REAL NOT NULL,
    nome_limpo TEXT NOT NULL,
    categoria_macro TEXT NOT NULL,
    subcategoria TEXT NOT NULL,
    saude_financeira INTEGER NOT NULL CHECK (saude_financeira IN (1, 2, 3)),
    saude_biologica INTEGER CHECK (saude_biologica IN (1, 2, 3) OR saude_biologica IS NULL),
    origem_classificacao TEXT NOT NULL DEFAULT 'mock',
    FOREIGN KEY (nota_id) REFERENCES notas(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS cache_produtos (
    descricao_normalizada TEXT PRIMARY KEY,
    descricao_bruta_exemplo TEXT NOT NULL,
    nome_limpo TEXT NOT NULL,
    categoria_macro TEXT NOT NULL,
    subcategoria TEXT NOT NULL,
    saude_financeira INTEGER NOT NULL CHECK (saude_financeira IN (1, 2, 3)),
    saude_biologica INTEGER CHECK (saude_biologica IN (1, 2, 3) OR saude_biologica IS NULL),
    hit_count INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL,
    atualizado_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS metricas_ia (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nota_id INTEGER,
    fase TEXT NOT NULL,
    modelo TEXT NOT NULL,
    modo TEXT NOT NULL,
    itens_total INTEGER NOT NULL DEFAULT 0,
    cache_hits INTEGER NOT NULL DEFAULT 0,
    itens_enviados_llm INTEGER NOT NULL DEFAULT 0,
    tokens_entrada INTEGER NOT NULL DEFAULT 0,
    tokens_saida INTEGER NOT NULL DEFAULT 0,
    tokens_totais INTEGER NOT NULL DEFAULT 0,
    tokens_economizados_estimados INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL,
    FOREIGN KEY (nota_id) REFERENCES notas(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS feedbacks_ia (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recorte TEXT NOT NULL,
    modo TEXT NOT NULL,
    modelo TEXT NOT NULL,
    resumo_json TEXT NOT NULL,
    parecer_json TEXT NOT NULL,
    tokens_totais INTEGER NOT NULL DEFAULT 0,
    criado_em TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_notas_data ON notas(data_compra);
CREATE INDEX IF NOT EXISTS idx_itens_nota ON itens(nota_id);
CREATE INDEX IF NOT EXISTS idx_itens_categoria ON itens(categoria_macro);
CREATE INDEX IF NOT EXISTS idx_itens_desc_norm ON itens(descricao_normalizada);
"""


def normalizar_descricao(texto: str) -> str:
    """Normaliza a descrição bruta de cupom para maximizar acertos no cache local.

    Exemplos:
    - '  ARR   T1 5KG ' -> 'arr t1 5kg'
    - 'Maçã Gala Kg.' -> 'maca gala kg'
    """
    sem_acentos = "".join(
        ch for ch in unicodedata.normalize("NFKD", texto or "") if not unicodedata.combining(ch)
    )
    limpo = re.sub(r"[^a-zA-Z0-9\s/\-]", " ", sem_acentos.lower())
    return re.sub(r"\s+", " ", limpo).strip()


def _agora_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DatabaseManager:
    """Gerenciador de acesso ao banco SQLite local."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        """Cria todas as tabelas e índices necessários caso ainda não existam."""
        with self._connection() as conn:
            conn.executescript(SCHEMA_SQL)

    def nota_existe(self, chave_acesso: Optional[str]) -> bool:
        """Verifica se uma nota com a mesma chave de acesso já foi importada."""
        if not chave_acesso:
            return False
        with self._connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM notas WHERE chave_acesso = ? LIMIT 1",
                (chave_acesso,),
            ).fetchone()
            return row is not None

    def buscar_cache(self, descricoes_normalizadas: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        """Consulta em lote itens já categorizados em `cache_produtos`."""
        unicas = sorted({d for d in descricoes_normalizadas if d})
        if not unicas:
            return {}

        placeholders = ",".join("?" for _ in unicas)
        query = f"""
            SELECT
                descricao_normalizada,
                descricao_bruta_exemplo,
                nome_limpo,
                categoria_macro,
                subcategoria,
                saude_financeira,
                saude_biologica,
                hit_count
            FROM cache_produtos
            WHERE descricao_normalizada IN ({placeholders})
        """
        with self._connection() as conn:
            rows = conn.execute(query, unicas).fetchall()
            return {row["descricao_normalizada"]: dict(row) for row in rows}

    def incrementar_cache_hits(self, descricoes_normalizadas: Iterable[str]) -> None:
        """Incrementa o contador de reutilizações para cada item resolvido via cache."""
        contagem: Dict[str, int] = {}
        for desc in descricoes_normalizadas:
            if desc:
                contagem[desc] = contagem.get(desc, 0) + 1
        if not contagem:
            return

        agora = _agora_iso()
        with self._connection() as conn:
            conn.executemany(
                """
                UPDATE cache_produtos
                SET hit_count = hit_count + ?, atualizado_em = ?
                WHERE descricao_normalizada = ?
                """,
                [(qtd, agora, desc) for desc, qtd in contagem.items()],
            )

    def salvar_cache_lote(
        self,
        entradas: Sequence[Tuple[str, str, ItemCategorizado]],
    ) -> None:
        """Insere ou atualiza itens categorizados em `cache_produtos`."""
        if not entradas:
            return

        agora = _agora_iso()
        registros = [
            (
                desc_norm,
                desc_bruta,
                cat.nome_limpo,
                cat.categoria_macro,
                cat.subcategoria,
                int(cat.saude_financeira),
                int(cat.saude_biologica) if cat.saude_biologica is not None else None,
                agora,
                agora,
            )
            for desc_norm, desc_bruta, cat in entradas
        ]
        with self._connection() as conn:
            conn.executemany(
                """
                INSERT INTO cache_produtos (
                    descricao_normalizada,
                    descricao_bruta_exemplo,
                    nome_limpo,
                    categoria_macro,
                    subcategoria,
                    saude_financeira,
                    saude_biologica,
                    hit_count,
                    criado_em,
                    atualizado_em
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                ON CONFLICT(descricao_normalizada) DO UPDATE SET
                    nome_limpo = excluded.nome_limpo,
                    categoria_macro = excluded.categoria_macro,
                    subcategoria = excluded.subcategoria,
                    saude_financeira = excluded.saude_financeira,
                    saude_biologica = excluded.saude_biologica,
                    atualizado_em = excluded.atualizado_em
                """,
                registros,
            )

    def salvar_nota_e_itens(
        self,
        nota: NotaExtraida,
        itens_classificados: Sequence[Dict[str, Any]],
    ) -> int:
        """Grava a nota fiscal e todos os seus itens já classificados em uma única transação."""
        agora = _agora_iso()
        with self._connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO notas (
                    chave_acesso,
                    url_origem,
                    estabelecimento,
                    categoria_estabelecimento,
                    data_compra,
                    valor_total,
                    origem,
                    criado_em
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    nota.chave_acesso,
                    nota.url_origem,
                    nota.estabelecimento,
                    nota.categoria_estabelecimento,
                    nota.data_compra,
                    float(nota.valor_total),
                    nota.origem,
                    agora,
                ),
            )
            nota_id = int(cursor.lastrowid)

            conn.executemany(
                """
                INSERT INTO itens (
                    nota_id,
                    descricao_bruta,
                    descricao_normalizada,
                    quantidade,
                    unidade,
                    valor_unitario,
                    valor_total,
                    nome_limpo,
                    categoria_macro,
                    subcategoria,
                    saude_financeira,
                    saude_biologica,
                    origem_classificacao
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        nota_id,
                        item["descricao_bruta"],
                        item["descricao_normalizada"],
                        float(item["quantidade"]),
                        item["unidade"],
                        float(item["valor_unitario"]),
                        float(item["valor_total"]),
                        item["nome_limpo"],
                        item["categoria_macro"],
                        item["subcategoria"],
                        int(item["saude_financeira"]),
                        int(item["saude_biologica"]) if item["saude_biologica"] is not None else None,
                        item["origem_classificacao"],
                    )
                    for item in itens_classificados
                ],
            )
            return nota_id

    def registrar_metrica_ia(
        self,
        *,
        nota_id: Optional[int],
        fase: str,
        modelo: str,
        modo: str,
        itens_total: int = 0,
        cache_hits: int = 0,
        itens_enviados_llm: int = 0,
        tokens_entrada: int = 0,
        tokens_saida: int = 0,
        tokens_totais: int = 0,
        tokens_economizados_estimados: int = 0,
    ) -> int:
        """Registra telemetria de cache hits e consumo real/economizado de tokens."""
        with self._connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO metricas_ia (
                    nota_id,
                    fase,
                    modelo,
                    modo,
                    itens_total,
                    cache_hits,
                    itens_enviados_llm,
                    tokens_entrada,
                    tokens_saida,
                    tokens_totais,
                    tokens_economizados_estimados,
                    criado_em
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    nota_id,
                    fase,
                    modelo,
                    modo,
                    int(itens_total),
                    int(cache_hits),
                    int(itens_enviados_llm),
                    int(tokens_entrada),
                    int(tokens_saida),
                    int(tokens_totais),
                    int(tokens_economizados_estimados),
                    _agora_iso(),
                ),
            )
            return int(cursor.lastrowid)

    def salvar_feedback_ia(
        self,
        *,
        recorte: str,
        modo: str,
        modelo: str,
        resumo_json: str,
        parecer: ParecerAnaliticoIA,
        tokens_totais: int = 0,
    ) -> int:
        """Salva o parecer analítico da Fase 2 para consulta rápida no dashboard."""
        with self._connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO feedbacks_ia (
                    recorte,
                    modo,
                    modelo,
                    resumo_json,
                    parecer_json,
                    tokens_totais,
                    criado_em
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    recorte,
                    modo,
                    modelo,
                    resumo_json,
                    parecer.model_dump_json(),
                    int(tokens_totais),
                    _agora_iso(),
                ),
            )
            return int(cursor.lastrowid)

    def obter_ultimo_feedback(self, recorte: str) -> Optional[Dict[str, Any]]:
        """Recupera o último parecer salvo para um recorte específico."""
        with self._connection() as conn:
            row = conn.execute(
                """
                SELECT id, recorte, modo, modelo, resumo_json, parecer_json, tokens_totais, criado_em
                FROM feedbacks_ia
                WHERE recorte = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (recorte,),
            ).fetchone()
            if not row:
                return None
            dados = dict(row)
            dados["parecer"] = ParecerAnaliticoIA.model_validate_json(dados["parecer_json"])
            dados["resumo"] = json.loads(dados["resumo_json"])
            return dados

    def listar_notas(self) -> List[Dict[str, Any]]:
        """Retorna todas as notas ordenadas da mais recente para a mais antiga."""
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    n.*,
                    COUNT(i.id) AS qtd_itens
                FROM notas n
                LEFT JOIN itens i ON i.nota_id = n.id
                GROUP BY n.id
                ORDER BY n.data_compra DESC, n.id DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def listar_itens_detalhados(self) -> List[Dict[str, Any]]:
        """Retorna todos os itens com metadados da nota associada."""
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT
                    i.*,
                    n.estabelecimento,
                    n.categoria_estabelecimento,
                    n.data_compra,
                    n.origem AS origem_nota
                FROM itens i
                INNER JOIN notas n ON n.id = i.nota_id
                ORDER BY n.data_compra DESC, i.id DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def listar_cache_produtos(self) -> List[Dict[str, Any]]:
        """Lista todos os produtos armazenados no cache local."""
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM cache_produtos
                ORDER BY hit_count DESC, atualizado_em DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def obter_metricas_ia(self) -> List[Dict[str, Any]]:
        """Retorna o histórico completo de telemetria de chamadas e cache."""
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM metricas_ia
                ORDER BY id DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def excluir_nota(self, nota_id: int) -> bool:
        """Exclui uma nota fiscal e seus itens em cascata."""
        with self._connection() as conn:
            cursor = conn.execute("DELETE FROM notas WHERE id = ?", (nota_id,))
            return cursor.rowcount > 0

    def limpar_dados_transacionais(self, limpar_cache: bool = False) -> None:
        """Remove notas, itens, métricas e feedbacks (e opcionalmente o cache de produtos)."""
        with self._connection() as conn:
            conn.execute("DELETE FROM itens;")
            conn.execute("DELETE FROM notas;")
            conn.execute("DELETE FROM metricas_ia;")
            conn.execute("DELETE FROM feedbacks_ia;")
            if limpar_cache:
                conn.execute("DELETE FROM cache_produtos;")
