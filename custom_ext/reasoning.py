"""FullQAPipeline plus a top-k summary table in the information panel.

Upstream renders one collapsible card per retrieved chunk, which is good for
reading evidence but poor for comparing documents at a glance. This subclass
adds a compact table above those cards: file name, page, vector similarity and
LLM relevance side by side.

The table has to be injected *after* the upstream generator clears the panel
(it yields a `content=None` document to wipe the previous turn), so the parent
generator is wrapped rather than prefixed.
"""

import html
import logging

from ktem.reasoning.simple import FullQAPipeline

from kotaemon.base import Document, RetrievedDocument

logger = logging.getLogger(__name__)

TABLE_CSS = (
    "width:100%;border-collapse:collapse;font-size:0.85em;margin-bottom:0.6em"
)
CELL = "padding:3px 6px;border-bottom:1px solid rgba(128,128,128,0.25)"


def render_summary_table(docs: list[RetrievedDocument]) -> str:
    """Compact overview of what was retrieved.

    Row order follows `docs`, which the LLM scorer has already reordered by
    relevance by the time this runs.
    """
    rows = []
    for doc in docs:
        name = doc.metadata.get("file_name") or "&lt;evidence&gt;"
        page = doc.metadata.get("page_label")
        label = f"{html.escape(str(name))}"
        if page not in (None, ""):
            label += f" <span style='opacity:0.6'>p{html.escape(str(page))}</span>"

        # -1.0 marks a full-text hit with no vector score attached
        similarity = "-" if doc.score in (None, -1.0) else f"{doc.score:.2f}"
        # LLMTrulensScoring normalizes its 0-10 rating down to 0-1
        llm_score = doc.metadata.get("llm_trulens_score")
        llm_cell = "-" if llm_score is None else f"{llm_score:.2f}"

        rows.append(
            f"<tr><td style='{CELL}'>{label}</td>"
            f"<td style='{CELL};text-align:right'>{similarity}</td>"
            f"<td style='{CELL};text-align:right'>{llm_cell}</td></tr>"
        )

    return (
        f"<h5 style='margin-bottom:0.3em'>검색된 문서 (top {len(docs)})</h5>"
        f"<table style='{TABLE_CSS}'>"
        f"<tr><th style='{CELL};text-align:left'>문서</th>"
        f"<th style='{CELL};text-align:right'>유사도</th>"
        f"<th style='{CELL};text-align:right'>LLM</th></tr>"
        + "".join(rows)
        + "</table>"
    )


class PgVectorQAPipeline(FullQAPipeline):
    """Standard RAG answering, with a retrieval summary on top of the evidence."""

    def show_citations_and_addons(self, answer, docs, question):
        injected = False
        for item in super().show_citations_and_addons(answer, docs, question):
            yield item

            # the panel-clearing signal - anything before it would be wiped
            if not injected and item.channel == "info" and item.content is None:
                if docs:
                    yield Document(
                        channel="info", content=render_summary_table(docs)
                    )
                injected = True

    @classmethod
    def get_user_settings(cls) -> dict:
        settings = super().get_user_settings()
        # The quick-settings bar is hidden, so these defaults are what users
        # actually get; highlighting is the point of the evidence panel.
        settings["highlight_citation"]["value"] = "highlight"
        return settings

    @classmethod
    def get_info(cls) -> dict:
        # The chat header reads reasoning.options["simple"] directly for its
        # Model and Citation dropdowns, so this pipeline has to keep that id
        # when it replaces the built-in one.
        return {
            "id": "simple",
            "name": "PgVector QA",
            "description": (
                "Answers from the external pgvector collection, with a top-k "
                "summary table (document name, similarity, LLM relevance) above "
                "the detailed evidence cards."
            ),
        }
