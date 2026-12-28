"""Static verification tests for infra/shared AWS Budgets Terraform bootstrap."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SHARED_DIR = REPO_ROOT / "infra" / "shared"


def test_shared_budgets_files_exist() -> None:
    expected = [
        "versions.tf",
        "providers.tf",
        "variables.tf",
        "budgets.tf",
        "outputs.tf",
        "terraform.tfvars.example",
    ]
    for filename in expected:
        assert (SHARED_DIR / filename).is_file(), f"Missing {filename} in infra/shared"


def test_budgets_defines_actual_and_forecasted_notifications() -> None:
    budgets_tf = (SHARED_DIR / "budgets.tf").read_text(encoding="utf-8")
    variables_tf = (SHARED_DIR / "variables.tf").read_text(encoding="utf-8")

    assert 'resource "aws_budgets_budget" "project_monthly"' in budgets_tf
    assert 'budget_type  = "COST"' in budgets_tf
    assert 'limit_unit   = "USD"' in budgets_tf
    assert 'time_unit    = "MONTHLY"' in budgets_tf
    assert 'notification_type          = "ACTUAL"' in budgets_tf
    assert 'notification_type          = "FORECASTED"' in budgets_tf
    assert "default     = [25, 50, 75, 100]" in variables_tf
    assert "default     = 20" in variables_tf


def test_tfvars_example_uses_placeholder_email_only() -> None:
    example = (SHARED_DIR / "terraform.tfvars.example").read_text(encoding="utf-8")
    assert "alerts@example.com" in example
