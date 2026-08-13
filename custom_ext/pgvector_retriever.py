"""Retrieval straight out of an existing pgvector table.

kotaemon normally owns ingestion: it writes chunks to a docstore and vectors to
a vector store, then joins them at query time. Here the table already exists on
a closed network and was populated elsewhere, so this retriever skips that
machinery entirely and returns fully-formed RetrievedDocuments in one query.

Column names are configuration, not code - the real schema is only visible
after the code is carried inside, so nothing here assumes a layout.

With PGVECTOR_DSN unset the retriever serves mock rows instead, which is what
makes the UI reviewable outside the closed network.
"""

import logging
from typing import Optional

from decouple import config

from kotaemon.base import Document, Param, RetrievedDocument
from kotaemon.indices.base import BaseRetrieval

logger = logging.getLogger(__name__)

DSN = config("PGVECTOR_DSN", default="")
TABLE = config("PGVECTOR_TABLE", default="document_chunks")
COL_ID = config("PGVECTOR_COL_ID", default="id")
COL_TEXT = config("PGVECTOR_COL_TEXT", default="content")
COL_EMBEDDING = config("PGVECTOR_COL_EMBEDDING", default="embedding")
COL_FILENAME = config("PGVECTOR_COL_FILENAME", default="file_name")
COL_PAGE = config("PGVECTOR_COL_PAGE", default="")
COL_PATH = config("PGVECTOR_COL_PATH", default="")
DISTANCE = config("PGVECTOR_DISTANCE", default="cosine")

# pgvector distance operators, and how to turn each distance into a
# higher-is-better score for the UI
OPERATORS = {
    "cosine": ("<=>", lambda d: 1.0 - d),
    "l2": ("<->", lambda d: 1.0 / (1.0 + d)),
    "ip": ("<#>", lambda d: -d),
}

MOCK_ROWS = [
    ("계약서.pdf", 3, "제12조 (계약의 해지) 당사자 일방은 30일 전 서면 통지로써 "
     "본 계약을 해지할 수 있다. 다만 중대한 귀책사유가 있는 경우에는 즉시 "
     "해지할 수 있다.", 0.82),
    ("규정.pdf", 1, "해지 통지는 등기우편 또는 전자문서의 형태로 이루어져야 하며, "
     "상대방에게 도달한 날을 기준으로 효력이 발생한다.", 0.79),
    ("별첨.pdf", 7, "계약 해지 시 정산은 해지일 기준 30일 이내에 완료한다. "
     "미지급 대금이 있는 경우 지연이자를 가산한다.", 0.71),
    ("공고.pdf", 2, "본 공고에 따른 계약은 표준계약서를 따르며, 해지 조건은 "
     "제12조에 준한다.", 0.68),
    ("부록.pdf", 9, "용어 정의: '해지'란 유효하게 성립한 계약의 효력을 장래에 "
     "향하여 소멸시키는 일방적 의사표시를 말한다.", 0.61),
]


class PgVectorRetriever(BaseRetrieval):
    """Query an external pgvector table and hand back RetrievedDocuments."""

    embedding = Param(None, help="Embedding model used for the query vector")
    llm_scorer = Param(None, help="Optional LLM relevance scorer")
    top_k: int = 5

    # ------------------------------------------------------------------ query
    def _mock(self, top_k: int) -> list[RetrievedDocument]:
        logger.info("PGVECTOR_DSN not set - serving mock rows")
        docs = []
        for i, (name, page, text, score) in enumerate(MOCK_ROWS[:top_k]):
            docs.append(
                RetrievedDocument(
                    text=text,
                    id_=f"mock-{i}",
                    score=score,
                    metadata={
                        "file_name": name,
                        "page_label": page,
                        "mock": True,
                    },
                )
            )
        return docs

    def _query(self, vector: list[float], top_k: int) -> list[RetrievedDocument]:
        import psycopg2
        from psycopg2 import sql

        operator, to_score = OPERATORS.get(DISTANCE, OPERATORS["cosine"])

        selected = [COL_ID, COL_TEXT]
        extra = [c for c in (COL_FILENAME, COL_PAGE, COL_PATH) if c]
        selected += extra

        query = sql.SQL(
            "SELECT {fields}, {emb} {op} %s::vector AS _distance "
            "FROM {table} ORDER BY {emb} {op} %s::vector LIMIT %s"
        ).format(
            fields=sql.SQL(", ").join(sql.Identifier(c) for c in selected),
            emb=sql.Identifier(COL_EMBEDDING),
            op=sql.SQL(operator),
            table=sql.Identifier(*TABLE.split(".")),
        )

        literal = "[" + ",".join(str(x) for x in vector) + "]"
        with psycopg2.connect(DSN) as conn:
            with conn.cursor() as cur:
                cur.execute(query, (literal, literal, top_k))
                rows = cur.fetchall()
                columns = [d[0] for d in cur.description]

        docs = []
        for row in rows:
            record = dict(zip(columns, row))
            metadata = {}
            if COL_FILENAME:
                metadata["file_name"] = record.get(COL_FILENAME)
            if COL_PAGE:
                metadata["page_label"] = record.get(COL_PAGE)
            if COL_PATH and record.get(COL_PATH):
                # both keys are required before the info panel offers [Preview]
                metadata["file_path"] = record[COL_PATH]
                metadata["file_type"] = "application/pdf"

            docs.append(
                RetrievedDocument(
                    text=record.get(COL_TEXT) or "",
                    id_=str(record.get(COL_ID)),
                    score=round(to_score(record["_distance"]), 4),
                    metadata=metadata,
                )
            )
        return docs

    def run(
        self, text: str | Document, top_k: Optional[int] = None, **kwargs
    ) -> list[RetrievedDocument]:
        top_k = top_k or self.top_k
        if not DSN:
            return self._mock(top_k)

        if self.embedding is None:
            raise ValueError("No embedding model configured for PgVectorRetriever")

        query = text.text if isinstance(text, Document) else text
        vector = self.embedding(query)[0].embedding
        docs = self._query(vector, top_k)
        logger.info("pgvector returned %d rows", len(docs))
        return docs

    def generate_relevant_scores(self, query: str, documents: list[RetrievedDocument]):
        """Called by FullQAPipeline after the answer is produced."""
        if not self.llm_scorer or not documents:
            return documents
        return self.llm_scorer(documents=documents, query=query)

    # --------------------------------------------------------------- settings
    @classmethod
    def get_user_settings(cls) -> dict:
        from ktem.llms.manager import llms

        try:
            default_llm = llms.get_default_name()
            llm_choices = list(llms.options().keys())
        except Exception as e:  # pragma: no cover - depends on app state
            logger.error(e)
            default_llm, llm_choices = None, []

        return {
            "num_retrieval": {
                "name": "Number of document chunks to retrieve",
                "value": 5,
                "component": "number",
            },
            "use_llm_reranking": {
                "name": "Use LLM relevant scoring",
                "value": True,
                "choices": [True, False],
                "component": "checkbox",
            },
            "reranking_llm": {
                "name": "LLM for relevant scoring",
                "value": default_llm,
                "component": "dropdown",
                "choices": llm_choices,
                "special_type": "llm",
            },
        }

    @classmethod
    def get_pipeline(cls, user_settings: dict, index_settings: dict, selected=None):
        from ktem.embeddings.manager import embedding_models_manager
        from ktem.llms.manager import llms

        from kotaemon.indices.rankings import LLMTrulensScoring

        scorer = None
        if user_settings.get("use_llm_reranking", True):
            scorer = LLMTrulensScoring()
            scorer.llm = llms.get(user_settings.get("reranking_llm"), llms.get_default())

        embedding = None
        try:
            embedding = embedding_models_manager[
                index_settings.get(
                    "embedding", embedding_models_manager.get_default_name()
                )
            ]
        except Exception as e:
            logger.warning("No embedding model available: %s", e)

        return cls(
            embedding=embedding,
            llm_scorer=scorer,
            top_k=user_settings.get("num_retrieval", 5),
        )
