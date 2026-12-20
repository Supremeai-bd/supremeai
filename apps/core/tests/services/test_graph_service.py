from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from core.tools.graph_service import GraphService

# বাংলা মন্তব্য: Neo4j নলেজ গ্রাফ সার্ভিসের লজিক টেস্ট করা হচ্ছে.


@pytest.mark.anyio
async def test_graph_service_dry_run():
    # বাংলা মন্তব্য: ক্রেডেনশিয়াল ছাড়া মক মোড ঠিকমতো কাজ করছে কিনা তার টেস্ট।
    with patch.dict("os.environ", {}, clear=True):
        service = GraphService()
        assert service.dry_run is True

        sync_result = await service.sync_skills_to_graph(
            [{"id": "1", "name": "Python", "category": "Coding"}]
        )
        assert sync_result is True

        rel_result = await service.create_relationship("1", "2", "DEPENDS_ON")
        assert rel_result is True

        path = await service.get_skill_path("Python", "FastAPI")
        assert "Dry-run Path Node 1" in path


@pytest.mark.anyio
async def test_graph_service_real_connection():
    # বাংলা মন্তব্য: ক্রেডেনশিয়াল থাকলে AsyncGraphDatabase ড্রাইভার কল হচ্ছে কিনা তা যাচাই করা।
    # বাংলা (#1580): `neo4j` package না থাকলে `AsyncGraphDatabase` None — তাই `.driver` attribute নয়,
    # পুরো symbol patch করে fake driver factory দেওয়া হয় (package থাকুক বা না থাকুক কাজ করে)।
    with patch("core.tools.graph_service.AsyncGraphDatabase") as mock_graph_db:
        mock_driver = mock_graph_db.driver
        mock_instance = AsyncMock()
        mock_driver.return_value = mock_instance

        with patch("core.tools.graph_service.settings") as mock_settings:
            mock_settings.neo4j_uri = "bolt://localhost:7687"  # is_local()
            mock_settings.neo4j_user = "neo4j"
            mock_settings.neo4j_password = "real_secret_pass"

            service = GraphService()
            assert service.dry_run is False

            # সেশন এবং ট্রানজ্যাকশন মক করা
            mock_session = AsyncMock()
            mock_instance.session = MagicMock()
            mock_instance.session.return_value.__aenter__.return_value = mock_session

            await service.sync_skills_to_graph(
                [
                    {
                        "id": "1",
                        "name": "Python",
                        "category": "Coding",
                        "description": "A programming language",
                    }
                ]
            )

            # Verify that a session was acquired and a transaction was run
            mock_instance.session.assert_called_once()
            mock_session.run.assert_called_once()

            await service.close()
            mock_instance.close.assert_called_once()


def test_graph_service_missing_driver_package_degrades_loudly(monkeypatch):
    # বাংলা মন্তব্য (#1580): credential আছে কিন্তু neo4j package নেই → crash নয়, dry-run।
    import sys

    monkeypatch.setattr(sys.modules[GraphService.__module__], "AsyncGraphDatabase", None)
    with patch("core.tools.graph_service.settings") as mock_settings:
        mock_settings.neo4j_uri = "bolt://localhost:7687"  # is_local()
        mock_settings.neo4j_user = "neo4j"
        mock_settings.neo4j_password = "real_secret_pass"
        service = GraphService()
    assert service.dry_run is True
    assert service.driver is None
