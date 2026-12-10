"""
/health é o healthcheck do Docker (fala direto com a API). /api/health é o que
o Caddy encaminha, usado pelo deploy.sh e pelo monitor externo, e devolve a
versão (SHA do commit) para conferir que o deploy subiu. Ver app/main.py.
"""
from app.core.config import settings


def test_health_responde_ok(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_api_health_devolve_status_e_versao(client, monkeypatch):
    monkeypatch.setattr(settings, "app_version", "abc123")
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "versao": "abc123"}
