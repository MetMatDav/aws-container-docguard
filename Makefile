.PHONY: help check-tools lint fmt test test-unit test-adversarial test-property tf-fmt tf-validate

PYTHON ?= python3

help:
	@echo "aws-container-docguard targets:"
	@echo "  make check-tools      Verify local CLI prerequisites (docker, terraform, aws, kubectl, kind)"
	@echo "  make lint             Run ruff lint checks"
	@echo "  make fmt              Format Python code with ruff"
	@echo "  make test             Run full pytest suite"
	@echo "  make test-unit        Run unit tests only"
	@echo "  make test-adversarial Run adversarial security tests"
	@echo "  make test-property    Run Hypothesis property-based tests"
	@echo "  make tf-fmt           Check Terraform formatting"
	@echo "  make tf-validate      Validate Terraform modules (when initialized)"

check-tools:
	@for cmd in docker terraform aws python3 uv git kubectl kind helm; do \
		if command -v $$cmd >/dev/null 2>&1; then \
			case $$cmd in \
				kubectl) ver="$$(kubectl version --client 2>/dev/null | head -n 1)" ;; \
				helm)    ver="$$(helm version --short 2>/dev/null | head -n 1)" ;; \
				*)       ver="$$($$cmd --version 2>/dev/null | head -n 1)" ;; \
			esac; \
			printf "  [ok] %-10s %s\n" "$$cmd" "$$ver"; \
		else \
			printf "  [--] %-10s not installed\n" "$$cmd"; \
		fi; \
	done

lint:
	uv run ruff check services tests benchmarks

fmt:
	uv run ruff format services tests benchmarks

test:
	uv run pytest -q

test-unit:
	uv run pytest -q tests/unit

test-adversarial:
	uv run pytest -q tests/adversarial

test-property:
	uv run pytest -q tests/property

tf-fmt:
	terraform fmt -check -recursive infra/

tf-validate:
	@for dir in infra/shared infra/ecs infra/eks; do \
		if [ -d "$$dir/.terraform" ]; then \
			echo "Validating $$dir..."; \
			(cd "$$dir" && terraform validate); \
		fi; \
	done
