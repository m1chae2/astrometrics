"""Tests for `DocumentationService`, behind the ``docs:*`` RPC methods."""

from backend.services.infrastructure.documentation_service import DocumentationService


def test_documentation_service_docs() -> None:
    """A page of the guides can be read by its path."""
    topic = DocumentationService().get_doc_topic("introduction/overview.md")
    assert len(topic["content"]) > 0


def test_documentation_service_api_docs() -> None:
    """Verify Python API documentation is available and properly formatted."""
    service = DocumentationService()

    index_doc = service.get_doc_topic("api/index")
    assert "Python API Reference" in index_doc["title"]
    assert "astrometricslib" in index_doc["content"]
    assert "wayfindinglib" in index_doc["content"]

    astro_doc = service.get_doc_topic("api/astrometricslib.rst")
    assert "astrometricslib" in astro_doc["title"]
    assert "TargetCatalog" in astro_doc["content"]

    way_doc = service.get_doc_topic("api/wayfindinglib.rst")
    assert "wayfindinglib" in way_doc["title"]
    assert "Observatory" in way_doc["content"]

    stub_doc = service.get_doc_topic("generated/astrometricslib.Astrometrics.rst")
    assert "Astrometrics" in stub_doc["title"]
    assert "sub-APIs" in stub_doc["content"]
