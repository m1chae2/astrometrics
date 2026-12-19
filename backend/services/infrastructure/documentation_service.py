"""The documentation topics the AI reads and the ``docs:*`` RPC methods serve.

Topics are the Markdown guides under ``documentation/`` plus the generated
API topics (`api_doc_generator`). The AI's ``docs_get`` tool reads them
through the backend.
"""

import logging
from pathlib import Path
from typing import Any

from astrometricslib.exceptions import NotFoundError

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

    def list_doc_topics(self) -> list[dict[str, Any]]:
        """List markdown documentation guides available for reading.

        Returns
        -------
        topics : `list` of `dict`
            List of documentation topics with ID, title, and relative path.
        """
        doc_root = self._get_doc_root()
        from .api_doc_generator import get_api_topics

        topics: list[dict[str, Any]] = [dict(t) for t in get_api_topics()]
        for doc_file in sorted(doc_root.rglob("*.md")):
            # Ignore build artifacts
            rel_parts = doc_file.relative_to(doc_root).parts
            if any(part.startswith(("_", ".")) for part in rel_parts):
                continue

            title = doc_file.stem.replace("_", " ").replace("-", " ").title()
            try:
                for line in doc_file.read_text(encoding="utf-8").splitlines():
                    if line.startswith("# "):
                        title = line[2:].strip()
                        break
            except (OSError, ValueError) as exc:
                logger.debug("Failed reading title for doc topic %s: %s", doc_file, exc)

            topic_id = str(doc_file.relative_to(doc_root).as_posix())
            if any(t["id"] == topic_id for t in topics):
                continue

            topics.append({
                "id": topic_id,
                "title": title,
                "path": topic_id,
                "category": rel_parts[0] if len(rel_parts) > 1 else "General",
            })
        return topics

    def search_doc_topics(self, query: str) -> list[dict[str, Any]]:
        """Find doc topics whose title, path, category, or body match `query`.

        Parameters
        ----------
        query : `str`
            Case-insensitive search text. An empty or blank query
            returns every topic, unfiltered.

        Returns
        -------
        matches : `list` of `dict`
            Topics from `list_doc_topics`, in the same order, each with
            an added `snippet` key (text surrounding the match) when
            the match was found in the body text rather than the
            title, path, or category.
        """
        topics = self.list_doc_topics()
        trimmed = query.strip().lower()
        if not trimmed:
            return topics

        matches: list[dict[str, Any]] = []
        for topic in topics:
            if (
                trimmed in topic["title"].lower()
                or trimmed in topic["path"].lower()
                or trimmed in (topic.get("category") or "").lower()
            ):
                matches.append(topic)
                continue

            try:
                content = self.get_doc_topic(topic["id"])["content"]
            except NotFoundError:
                continue

            match_pos = content.lower().find(trimmed)
            if match_pos == -1:
                continue

            snippet_start = max(0, match_pos - 40)
            snippet_end = min(len(content), match_pos + len(trimmed) + 40)
            snippet = content[snippet_start:snippet_end].replace("\n", " ").strip()
            matches.append({**topic, "snippet": snippet})

        return matches

    def get_doc_topic(self, topic_id: str) -> dict[str, Any]:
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
