"""Repository hygiene tests enforcing public-repo safety and project conventions.

Verifies that tracked files do not leak real AWS account IDs, personal emails,
local home-directory paths, credentials, prohibited attribution trailers, or
em dashes inside Terraform AWS resource names/descriptions.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SELF_PATH = Path(__file__).resolve()

SAFE_ACCOUNT_IDS = {"123456789012", "111122223333", "000000000000"}
SAFE_EMAIL_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "localhost",
    "users.noreply.github.com",
}

ARN_ACCOUNT_RE = re.compile(r"arn:aws[a-z-]*:[a-z0-9-]+:[a-z0-9-]*:(\d{12}):")
EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,}))")
HOME_PATH_RE = re.compile(r"(?:/home/[A-Za-z0-9._-]+/|/Users/[A-Za-z0-9._-]+/|C:\\Users\\)")
AWS_KEY_RE = re.compile(r"\b(?:AK" + r"IA|AS" + r"IA)[0-9A-Z]{16}\b")
PRIVATE_KEY_RE = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")
TF_ATTR_EM_DASH_RE = re.compile(r'^\s*(?:name|description)\s*=\s*".*\u2014.*"', re.MULTILINE)


def _tracked_text_files() -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=REPO_ROOT,
        capture_output=True,
        check=True,
    )
    paths: list[Path] = []
    for raw in result.stdout.split(b"\x00"):
        if not raw:
            continue
        path = (REPO_ROOT / raw.decode("utf-8")).resolve()
        if not path.is_file() or path == SELF_PATH:
            continue
        if path.name == "uv.lock":
            continue
        paths.append(path)
    return paths


def _read_text_or_none(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None


def test_no_real_aws_account_ids_in_arns() -> None:
    violations: list[str] = []
    for path in _tracked_text_files():
        text = _read_text_or_none(path)
        if text is None:
            continue
        for match in ARN_ACCOUNT_RE.finditer(text):
            account_id = match.group(1)
            if account_id not in SAFE_ACCOUNT_IDS:
                rel = path.relative_to(REPO_ROOT)
                violations.append(f"{rel}: unexpected AWS account ID {account_id}")
    assert not violations, "\n".join(violations)


def test_no_personal_emails_in_tracked_files() -> None:
    violations: list[str] = []
    for path in _tracked_text_files():
        text = _read_text_or_none(path)
        if text is None:
            continue
        for match in EMAIL_RE.finditer(text):
            email, domain = match.group(1), match.group(2).lower()
            is_safe = domain in SAFE_EMAIL_DOMAINS or domain.endswith(
                (".example.com", ".example.org", ".example.net")
            )
            if not is_safe:
                rel = path.relative_to(REPO_ROOT)
                violations.append(f"{rel}: non-placeholder email {email}")
    assert not violations, "\n".join(violations)


def test_no_local_home_paths_in_tracked_files() -> None:
    violations: list[str] = []
    for path in _tracked_text_files():
        text = _read_text_or_none(path)
        if text is None:
            continue
        for match in HOME_PATH_RE.finditer(text):
            rel = path.relative_to(REPO_ROOT)
            violations.append(f"{rel}: local home path fragment {match.group(0)!r}")
    assert not violations, "\n".join(violations)


def test_no_aws_keys_or_private_keys_in_tracked_files() -> None:
    violations: list[str] = []
    for path in _tracked_text_files():
        text = _read_text_or_none(path)
        if text is None:
            continue
        if AWS_KEY_RE.search(text):
            violations.append(f"{path.relative_to(REPO_ROOT)}: AWS access key pattern detected")
        if PRIVATE_KEY_RE.search(text):
            violations.append(f"{path.relative_to(REPO_ROOT)}: private key header detected")
    assert not violations, "\n".join(violations)


def test_no_co_authored_by_in_git_history() -> None:
    result = subprocess.run(
        ["git", "log", "--format=%H %B"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "co-authored-by:" not in result.stdout.lower(), "Co-Authored-By trailer found in git log"


def test_no_em_dashes_in_terraform_names_or_descriptions() -> None:
    violations: list[str] = []
    for path in _tracked_text_files():
        if path.suffix != ".tf":
            continue
        text = _read_text_or_none(path)
        if text is None:
            continue
        if TF_ATTR_EM_DASH_RE.search(text):
            violations.append(f"{path.relative_to(REPO_ROOT)}: em dash in name/description")
    assert not violations, "\n".join(violations)
