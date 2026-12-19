"""Tests for `DocumentationService`, behind the ``docs:*`` RPC methods."""

from backend.services.infrastructure.documentation_service import DocumentationService


def test_documentation_service_docs() -> None:
    """Verify documentation topics listing and retrieval."""
    service = DocumentationService()
    topics = service.list_doc_topics()
    assert len(topics) > 0

    first_topic = topics[0]
    topic_data = service.get_doc_topic(first_topic["id"])
    assert len(topic_data["content"]) > 0


def test_documentation_service_search_matches_title_and_body() -> None:
    """Verify search_doc_topics matches on title and on body text."""
    service = DocumentationService()

    all_topics = service.list_doc_topics()
    assert len(all_topics) > 0

    # A blank query returns every topic, unfiltered.
    assert service.search_doc_topics("   ") == all_topics

    # A known title is found without a snippet: the match is in the title.
    first_topic = all_topics[0]
    title_matches = service.search_doc_topics(first_topic["title"][:6])
    matched_topic = next(t for t in title_matches if t["id"] == first_topic["id"])
    assert "snippet" not in matched_topic

    # Text only in a topic's body returns the topic with a snippet.
    topic_data = service.get_doc_topic(first_topic["id"])
    body_only_phrase = topic_data["content"].strip().splitlines()[-1].strip()
    if body_only_phrase and body_only_phrase not in first_topic["title"]:
        body_matches = service.search_doc_topics(body_only_phrase)
        found = next((t for t in body_matches if t["id"] == first_topic["id"]), None)
        assert found is not None
        assert "snippet" in found


def test_documentation_service_api_docs() -> None:
    """Verify Python API documentation is available and properly formatted."""
    service = DocumentationService()
    topics = service.list_doc_topics()

    api_topics = [t for t in topics if t.get("category") == "API Reference"]
    assert len(api_topics) >= 3

    topic_ids = [t["id"] for t in api_topics]
    assert "api/index" in topic_ids
    assert "api/astrometricslib" in topic_ids
    assert "api/wayfindinglib" in topic_ids

    index_doc = service.get_doc_topic("api/index")
    assert "Python API Reference" in index_doc["title"]
    assert "astrometricslib" in index_doc["content"]
    assert "wayfindinglib" in index_doc["content"]

    astro_doc = service.get_doc_topic("api/astrometricslib.rst")
    assert "astrometricslib" in astro_doc["title"]
    assert "TargetCatalog" in astro_doc["content"]

    way_doc = service.get_doc_topic("api/wayfindinglib.rst")
    assert "wayfindinglib" in way_doc["title"]
    assert "ObservatoryControl" in way_doc["content"]

    stub_doc = service.get_doc_topic("generated/astrometricslib.Astrometrics.rst")
    assert "Astrometrics" in stub_doc["title"]
    assert "sub-APIs" in stub_doc["content"]
