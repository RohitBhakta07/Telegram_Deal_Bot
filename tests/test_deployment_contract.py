"""
tests/test_deployment_contract.py — Verify production deployment contracts.
"""
import os
from pathlib import Path
import re

BASE_DIR = Path(__file__).resolve().parent.parent


def test_dockerfile_contract():
    dockerfile_path = BASE_DIR / "Dockerfile"
    assert dockerfile_path.exists(), "Dockerfile must exist"
    content = dockerfile_path.read_text(encoding="utf-8")

    # Base image pinned
    assert "FROM python:3.11-slim-bookworm" in content

    # Non-root user with UID 10001
    assert "10001" in content
    assert "USER 10001:10001" in content

    # fonts-noto-core for rupee symbol and clean fonts
    assert "fonts-noto-core" in content

    # Healthcheck probes /health/live
    assert "HEALTHCHECK" in content
    assert "/health/live" in content

    # Volume declared for data persistence
    assert "VOLUME /var/lib/deal-hunter" in content

    # No secrets in layers
    assert "BOT_TOKEN" not in content
    assert "ENCRYPTION_KEY" not in content


def test_dockerignore_contract():
    dockerignore_path = BASE_DIR / ".dockerignore"
    assert dockerignore_path.exists(), ".dockerignore must exist"
    content = dockerignore_path.read_text(encoding="utf-8")

    required_patterns = [
        "**/.env",
        "**/*.db",
        "**/sessions/",
        "**/backups/",
        "**/*.enc",
        "**/.git",
    ]
    for pat in required_patterns:
        assert pat in content, f".dockerignore missing pattern: {pat}"


def test_compose_yaml_contract():
    compose_path = BASE_DIR / "deploy" / "compose.yaml"
    assert compose_path.exists(), "deploy/compose.yaml must exist"
    content = compose_path.read_text(encoding="utf-8")

    # Services
    assert "app:" in content
    assert "caddy:" in content

    # Security: app port loopback only or private
    assert '"127.0.0.1:8000:8000"' in content
    assert '"0.0.0.0:8000:8000"' not in content

    # Read-only secret mount
    assert ":ro" in content
    assert "/run/secrets/deal_hunter_env" in content

    # Non-root user
    assert '"10001:10001"' in content

    # Caddy publishes 80 and 443
    assert '"80:80"' in content
    assert '"443:443"' in content

    # Named volumes
    assert "deal_hunter_data:" in content
    assert "caddy_data:" in content


def test_caddyfile_contract():
    caddy_path = BASE_DIR / "deploy" / "Caddyfile"
    assert caddy_path.exists(), "deploy/Caddyfile must exist"
    content = caddy_path.read_text(encoding="utf-8")

    # Reverse proxy to app:8000
    assert "reverse_proxy app:8000" in content

    # Security headers
    assert "X-Content-Type-Options" in content
    assert "X-Frame-Options" in content
    assert "Referrer-Policy" in content

    # Upstream health check
    assert "health_uri /health/live" in content


def test_production_env_example():
    env_example_path = BASE_DIR / "deploy" / "production.env.example"
    assert env_example_path.exists(), "deploy/production.env.example must exist"
    content = env_example_path.read_text(encoding="utf-8")

    # Master keys present as placeholders
    assert "ENCRYPTION_KEY=" in content
    assert "FLASK_SECRET_KEY=" in content
    assert "BACKUP_ENCRYPTION_KEY=" in content
    assert "DOMAIN=" in content

    # No hardcoded real secrets
    assert "replace_with_" in content


def test_requirements_contract():
    req_path = BASE_DIR / "requirements.txt"
    content = req_path.read_text(encoding="utf-8")
    assert "waitress" in content
    assert "playwright" in content
    assert "cryptography" in content
    assert "Pillow" in content

    dev_req_path = BASE_DIR / "requirements-dev.txt"
    assert dev_req_path.exists()
    dev_content = dev_req_path.read_text(encoding="utf-8")
    assert "-r requirements.txt" in dev_content
    assert "pytest" in dev_content


def test_watchdog_units_contract():
    service_path = BASE_DIR / "deploy" / "deal-hunter-watchdog.service"
    timer_path = BASE_DIR / "deploy" / "deal-hunter-watchdog.timer"
    assert service_path.exists()
    assert timer_path.exists()

    service_content = service_path.read_text(encoding="utf-8")
    assert "watchdog.py" in service_content
    assert "/health/live" in service_content
