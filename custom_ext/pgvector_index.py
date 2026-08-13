"""BaseIndex wiring for the external pgvector table.

The index owns no storage and ingests nothing - the table is populated by a
separate pipeline on the closed network. Returning None from the two UI hooks
is what removes the upload tab and the left-hand file selector, leaving the
chat screen with just the conversation list.
"""

import logging
from typing import Any, Optional

from ktem.index.base import BaseIndex

from .pgvector_retriever import PgVectorRetriever
from .pgvector_selector import HiddenSelector

logger = logging.getLogger(__name__)


class PgVectorIndex(BaseIndex):
    """Read-only index over an externally managed pgvector table."""

    def __init__(self, app, id, name, config):
        super().__init__(app, id, name, config)
        self._selector_ui = None

    def on_create(self):
        """No resources to provision - the table already exists."""

    def on_delete(self):
        """Never drop an externally owned table."""

    def on_start(self):
        """Nothing to warm up."""

    def get_index_page_ui(self):
        return None  # no upload tab

    def get_selector_component_ui(self):
        # Hidden placeholder rather than None - see pgvector_selector for why
        if self._selector_ui is None:
            self._selector_ui = HiddenSelector(self._app, self)
        return self._selector_ui

    def get_user_settings(self) -> dict:
        return PgVectorRetriever.get_user_settings()

    @classmethod
    def get_admin_settings(cls) -> dict:
        from ktem.embeddings.manager import embedding_models_manager

        try:
            default = embedding_models_manager.get_default_name()
            choices = list(embedding_models_manager.options().keys())
        except Exception as e:  # pragma: no cover - depends on app state
            logger.error(e)
            default, choices = "", []

        return {
            "embedding": {
                "name": "Embedding model (must match the one used to build the table)",
                "value": default,
                "component": "dropdown",
                "choices": choices,
                "special_type": "embedding",
            },
        }

    def get_indexing_pipeline(self, settings: dict, user_id: Optional[int]):
        raise NotImplementedError(
            "This index is read-only. The pgvector table is populated by an "
            "external pipeline."
        )

    def get_retriever_pipelines(
        self, settings: dict, user_id: int, selected: Any = None
    ) -> list:
        prefix = f"index.options.{self.id}."
        stripped = {
            key[len(prefix) :]: value
            for key, value in settings.items()
            if key.startswith(prefix)
        }
        return [PgVectorRetriever.get_pipeline(stripped, self.config, selected)]
