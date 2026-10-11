from unittest.mock import Mock

from core.rag.extractor.jina_reader_extractor import JinaReaderWebExtractor


class TestJinaReaderWebExtractor:
    def test_extract_crawl_mode_returns_document(self):
        website_service = Mock()
        website_service.get_crawl_url_data.return_value = {
            "content": "markdown-content",
            "url": "https://example.com",
            "description": "desc",
            "title": "title",
        }

        extractor = JinaReaderWebExtractor(
            "https://example.com", "job-1", "tenant-1", mode="crawl", website_service=website_service
        )
        docs = extractor.extract()

        assert len(docs) == 1
        assert docs[0].page_content == "markdown-content"
        assert docs[0].metadata == {
            "source_url": "https://example.com",
            "description": "desc",
            "title": "title",
        }

    def test_extract_crawl_mode_with_missing_data_returns_empty(self):
        website_service = Mock()
        website_service.get_crawl_url_data.return_value = None

        extractor = JinaReaderWebExtractor(
            "https://example.com", "job-1", "tenant-1", mode="crawl", website_service=website_service
        )

        assert extractor.extract() == []

    def test_extract_non_crawl_mode_returns_empty(self):
        website_service = Mock()
        website_service.get_crawl_url_data.return_value = {"content": "unused"}
        extractor = JinaReaderWebExtractor(
            "https://example.com", "job-1", "tenant-1", mode="scrape", website_service=website_service
        )
        mock_get_crawl = website_service.get_crawl_url_data

        assert extractor.extract() == []
        mock_get_crawl.assert_not_called()
