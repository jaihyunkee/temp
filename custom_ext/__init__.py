"""Custom extensions for the closed-network deployment.

Everything in this package is additive - no upstream kotaemon/ktem file is
modified, so the repo can still be updated with `git pull`.

Contents:
    internal_llm        - ChatLLM for the internal /api/v1/responses gateway
    internal_embeddings - BaseEmbeddings for the watsonx-style bge-m3 deployment
    pgvector_retriever  - retrieval straight out of an existing pgvector table
    pgvector_index      - BaseIndex wiring, with indexing/upload disabled
    reasoning           - FullQAPipeline + a top-k summary table in the info panel

Wiring lives in flowsettings.py; configuration lives in .env.
"""
