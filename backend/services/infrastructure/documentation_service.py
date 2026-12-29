"""The documentation topics the AI reads and the ``docs:*`` RPC methods serve.

Topics are the Markdown guides under ``documentation/`` plus the generated
API topics (`api_doc_generator`). The AI's ``docs_get`` tool reads them
through the backend.
"""

import logging
from pathlib import Path

from astrometricslib.exceptions import NotFoundError
from backend.rpc_answers import DocumentationTopic

logger = logging.getLogger(__name__)


class DocumentationService:
    """List, search and read the documentation topics."""

    def _get_doc_root(self) -> Path:
        """Return root documentation path.

        Returns
        -------
        doc_dir : `Path`
            Path pointing to the repository's documentation directory.
        """
        return Path(__file__).resolve().parent.parent.parent.parent / "documentation"

    def get_doc_topic(self, topic_id: str) -> DocumentationTopic:
        """Retrieve markdown content for a documentation topic.

        Parameters
        ----------
        topic_id : `str`
            Relative path or topic ID.

        Returns
        -------
        data : `dict[str, Any]`
            Topic ID, title, and markdown content.

        Raises
        ------
        NotFoundError
            If the requested documentation file does not exist.
        """
        from .api_doc_generator import get_api_topic_content

        # 1. Check virtual / generated API documentation
        api_topic = get_api_topic_content(topic_id)
        if api_topic is not None:
            return api_topic

        # 2. Check filesystem documentation
        doc_root = self._get_doc_root()
        safe_path = (doc_root / topic_id).resolve()
        if not safe_path.exists() or not safe_path.is_file():
            fallback_md = (doc_root / f"{topic_id}.md").resolve()
            if fallback_md.exists() and fallback_md.is_file():
                safe_path = fallback_md
            else:
                raise NotFoundError(f"Documentation topic {topic_id!r} not found.")

        if not str(safe_path).startswith(str(doc_root)):
            raise NotFoundError(f"Documentation topic {topic_id!r} not found.")

        content = safe_path.read_text(encoding="utf-8")
        title = safe_path.stem.replace("_", " ").replace("-", " ").title()
        for line in content.splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                break

        return {
            "id": topic_id,
            "title": title,
            "content": content,
        }
