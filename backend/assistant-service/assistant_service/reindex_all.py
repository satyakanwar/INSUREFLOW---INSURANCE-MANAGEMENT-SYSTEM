"""Queue every knowledge document for re-indexing (after changing the embedding model, its dimensions or the search index).

    .\\.venv\\Scripts\\python -m assistant_service.reindex_all          (run inside backend\\assistant-service)

The running service's ingestion worker then rebuilds each document. Answers keep using the previously indexed revision of a
document until its new revision is live. Same effect as POST /api/v1/assistant/documents/reindex-all (knowledge:manage).
"""

import logging

from insureflow_common.db import Database

from .blobstore import build_blob_store
from .config import Settings
from .knowledge_docs import KnowledgeDocumentService


def main() -> int:  # pragma: no cover - thin CLI over KnowledgeDocumentService.reindex_all (tested)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = Settings()
    settings.assert_knowledge_config()
    db = Database(settings.database_url)
    with db.session() as session:
        n = KnowledgeDocumentService(session, build_blob_store(settings), settings).reindex_all(None)
    print(f"Queued {n} document(s) for re-indexing with embedding model {settings.embedding_model_id!r}.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
