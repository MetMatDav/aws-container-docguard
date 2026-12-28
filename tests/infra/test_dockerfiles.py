"""Static security and best-practice tests for api and worker Dockerfiles."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_dockerfiles_use_multistage_non_root_numeric_uid_and_exec_cmd() -> None:
    for rel in ("services/api/Dockerfile", "services/worker/Dockerfile"):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert text.count("FROM ") >= 2, f"{rel} must use multi-stage builds"
        assert "USER 10001:10001" in text, f"{rel} must run as numeric non-root UID 10001"
        assert 'CMD ["' in text, f"{rel} must use exec-form JSON CMD for SIGTERM delivery"
        assert "PYTHONDONTWRITEBYTECODE=1" in text, (
            f"{rel} should disable .pyc writes for readOnly FS"
        )
        assert "PYTHONUNBUFFERED=1" in text, f"{rel} should stream unbuffered logs"


def test_api_image_excludes_worker_binaries_and_code() -> None:
    api_df = (REPO_ROOT / "services/api/Dockerfile").read_text(encoding="utf-8")
    assert "tesseract" not in api_df.lower()
    assert "--extra api" in api_df
    assert "services/worker" not in api_df


def test_worker_image_includes_tesseract_and_exposes_no_ports() -> None:
    worker_df = (REPO_ROOT / "services/worker/Dockerfile").read_text(encoding="utf-8")
    assert "tesseract-ocr" in worker_df
    assert "--extra worker" in worker_df
    assert "EXPOSE " not in worker_df
    assert "services/api" not in worker_df


def test_dockerignore_blocks_secrets_and_infra_state() -> None:
    ignore = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")
    for pattern in (".git", ".venv", "infra", "*.tfvars", "*.tfstate"):
        assert pattern in ignore, f".dockerignore missing required exclusion: {pattern}"
