from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app import main
from app.main import app
from app.settings import settings

client = TestClient(app)


def test_health() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_readiness_checks_database(monkeypatch) -> None:
    session_factory = MagicMock()
    session = session_factory.return_value.__enter__.return_value
    monkeypatch.setattr(main, "SessionLocal", session_factory)
    assert client.get("/ready").json() == {"ok": True}
    assert session.execute.call_count == 2
    session.execute.side_effect = SQLAlchemyError("internal database detail")
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"detail": "Service is not ready"}


def test_user_home_links_back_to_studyforge(monkeypatch) -> None:
    monkeypatch.setattr(settings, "studyforge_web_url", "http://localhost:4200")
    response = client.get("/")
    assert response.status_code == 200
    assert "StudyForge Support" in response.text
    assert "Back to StudyForge" in response.text
    assert 'href="http://localhost:4200"' in response.text
    assert "Sign in" in response.text
    assert "Anonymous tickets are not allowed" in response.text


def test_staff_home_has_signin() -> None:
    response = client.get("/staff")
    assert response.status_code == 200
    assert "Sign in" in response.text
    assert "require-staff" in response.text
