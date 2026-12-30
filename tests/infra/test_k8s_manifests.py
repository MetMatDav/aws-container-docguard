"""Static & optional live-cluster verification for Kubernetes manifests and Kyverno policies.

Static tests run everywhere (no cluster required) by rendering Kustomize overlays
with `kubectl kustomize` and asserting security, FinOps, and ECS-parity invariants.

Set `DOCGUARD_LIVE_K8S_TEST=1` against a cluster with Kyverno installed (local `kind`
or ephemeral EKS) to also execute Failure Mode #5 live against the admission webhook.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
K8S_DIR = REPO_ROOT / "k8s"
LOCAL_OVERLAY = K8S_DIR / "overlays" / "local-kind"
EKS_OVERLAY = K8S_DIR / "overlays" / "eks"
KYVERNO_LOCAL_OVERLAY = K8S_DIR / "policies" / "kyverno" / "overlays" / "local-kind"
KYVERNO_EKS_OVERLAY = K8S_DIR / "policies" / "kyverno" / "overlays" / "eks"
RIGGED_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "kyverno_rigged"


def _render_kustomize(overlay_dir: Path) -> list[dict[str, Any]]:
    kubectl = shutil.which("kubectl")
    if not kubectl:
        pytest.skip("kubectl not installed")
    result = subprocess.run(
        [kubectl, "kustomize", str(overlay_dir)],
        check=True,
        capture_output=True,
        text=True,
    )
    docs = [doc for doc in yaml.safe_load_all(result.stdout) if doc is not None]
    assert docs, f"Empty kustomize render for {overlay_dir}"
    return docs


def _find_doc(docs: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any]:
    for doc in docs:
        if doc.get("kind") == kind and doc.get("metadata", {}).get("name") == name:
            return doc
    raise AssertionError(f"Could not find {kind}/{name} in rendered manifests")


@pytest.mark.parametrize("overlay_dir", [LOCAL_OVERLAY, EKS_OVERLAY])
def test_workloads_maintain_hardening_and_ecs_resource_parity(overlay_dir: Path) -> None:
    docs = _render_kustomize(overlay_dir)
    raw = yaml.safe_dump_all(docs)
    assert "REPLACE_IN_OVERLAY" not in raw

    ns = _find_doc(docs, "Namespace", "docguard")
    ns_labels = ns["metadata"]["labels"]
    assert ns_labels["pod-security.kubernetes.io/enforce"] == "restricted"
    assert ns_labels["cost-center"] == "docguard"

    for sa_name in ("docguard-api", "docguard-worker"):
        sa = _find_doc(docs, "ServiceAccount", sa_name)
        assert sa["automountServiceAccountToken"] is False

    expected_sizing = {
        "docguard-api": ("250m", "512Mi", 30),
        "docguard-worker": ("500m", "1024Mi", 60),
    }
    for dep_name, (cpu, mem, grace_s) in expected_sizing.items():
        dep = _find_doc(docs, "Deployment", dep_name)
        assert dep["metadata"]["labels"]["cost-center"] == "docguard"
        pod_meta = dep["spec"]["template"]["metadata"]
        assert pod_meta["labels"]["cost-center"] == "docguard"

        pod_spec = dep["spec"]["template"]["spec"]
        assert pod_spec["automountServiceAccountToken"] is False
        assert pod_spec["terminationGracePeriodSeconds"] == grace_s
        assert pod_spec["securityContext"]["runAsNonRoot"] is True
        assert pod_spec["securityContext"]["runAsUser"] == 10001
        assert pod_spec["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"

        container = pod_spec["containers"][0]
        assert not container["image"].endswith(":latest")
        assert container["securityContext"]["readOnlyRootFilesystem"] is True
        assert container["securityContext"]["allowPrivilegeEscalation"] is False
        assert container["securityContext"]["capabilities"]["drop"] == ["ALL"]
        assert container["resources"]["requests"] == {"cpu": cpu, "memory": mem}
        assert container["resources"]["limits"] == {"cpu": cpu, "memory": mem}

        mount_paths = {m["mountPath"] for m in container["volumeMounts"]}
        assert "/tmp" in mount_paths

    worker_netpol = _find_doc(docs, "NetworkPolicy", "docguard-worker-deny-ingress")
    api_netpol = _find_doc(docs, "NetworkPolicy", "docguard-api-allow-http-only")
    assert api_netpol["spec"]["ingress"][0]["ports"] == [{"protocol": "TCP", "port": 8000}]
    assert worker_netpol["spec"]["ingress"] == []
    if overlay_dir == EKS_OVERLAY:
        # EKS enforces two-sided L3/L4 isolation (ECS SG parity) without breaking local-kind.
        assert worker_netpol["spec"]["policyTypes"] == ["Ingress", "Egress"]
        assert any(
            rule.get("to", [{}])[0].get("ipBlock", {}).get("cidr") == "169.254.170.23/32"
            for rule in worker_netpol["spec"]["egress"]
        )
        assert any(
            "169.254.0.0/16" in rule.get("to", [{}])[0].get("ipBlock", {}).get("except", [])
            for rule in worker_netpol["spec"]["egress"]
        )
        assert "from" in api_netpol["spec"]["ingress"][0]
        from_cidrs = [peer["ipBlock"]["cidr"] for peer in api_netpol["spec"]["ingress"][0]["from"]]
        assert from_cidrs == ["10.42.0.0/24", "10.42.1.0/24"]
    else:
        assert worker_netpol["spec"]["policyTypes"] == ["Ingress"]


def test_eks_overlay_uses_private_ecr_pod_identity_auto_alb_and_keda() -> None:
    docs = _render_kustomize(EKS_OVERLAY)

    cm = _find_doc(docs, "ConfigMap", "docguard-config")
    data = cm["data"]
    assert "AWS_ACCESS_KEY_ID" not in data
    assert "AWS_SECRET_ACCESS_KEY" not in data
    assert "AWS_ENDPOINT_URL" not in data
    assert data["BEDROCK_MODE"] == "bedrock"
    assert data["BEDROCK_MODEL_ID"] == "us.amazon.nova-2-lite-v1:0"
    assert int(data["BEDROCK_MAX_TOKENS"]) <= 1024

    api_dep = _find_doc(docs, "Deployment", "docguard-api")
    api_spec = api_dep["spec"]["template"]["spec"]
    assert (
        ".dkr.ecr.us-east-1.amazonaws.com/docguard-lab-api:v" in api_spec["containers"][0]["image"]
    )
    assert api_spec["nodeSelector"] == {
        "kubernetes.io/arch": "amd64",
        "karpenter.sh/capacity-type": "on-demand",
    }

    worker_dep = _find_doc(docs, "Deployment", "docguard-worker")
    assert worker_dep["spec"]["replicas"] == 0
    worker_spec = worker_dep["spec"]["template"]["spec"]
    assert (
        ".dkr.ecr.us-east-1.amazonaws.com/docguard-lab-worker:v"
        in worker_spec["containers"][0]["image"]
    )
    assert worker_spec["nodeSelector"] == {
        "kubernetes.io/arch": "amd64",
        "karpenter.sh/capacity-type": "spot",
    }
    assert any(
        t["key"] == "docguard.io/workload" and t["value"] == "spot-worker"
        for t in worker_spec["tolerations"]
    )

    ic = _find_doc(docs, "IngressClass", "docguard-auto-alb")
    assert ic["spec"]["controller"] == "eks.amazonaws.com/alb"
    icp = _find_doc(docs, "IngressClassParams", "docguard-auto-alb")
    assert icp["spec"]["scheme"] == "internet-facing"

    ing = _find_doc(docs, "Ingress", "docguard-api")
    assert ing["spec"]["ingressClassName"] == "docguard-auto-alb"
    assert ing["metadata"]["annotations"]["alb.ingress.kubernetes.io/inbound-cidrs"].endswith("/32")

    ta = _find_doc(docs, "TriggerAuthentication", "docguard-sqs-pod-identity")
    assert ta["spec"]["podIdentity"]["provider"] == "aws"

    so = _find_doc(docs, "ScaledObject", "docguard-worker-sqs")
    assert so["spec"]["minReplicaCount"] == 0
    assert so["spec"]["maxReplicaCount"] == 6
    assert so["spec"]["pollingInterval"] == 15
    assert so["spec"]["cooldownPeriod"] == 60


def test_kyverno_policies_enforce_all_four_guardrails() -> None:
    expected_policies = {
        "require-non-root-and-readonly-fs",
        "require-resource-requests-limits",
        "require-cost-center-label",
        "restrict-image-registry",
    }

    for overlay_dir, expect_local_deps_excluded in (
        (KYVERNO_LOCAL_OVERLAY, True),
        (KYVERNO_EKS_OVERLAY, False),
    ):
        docs = _render_kustomize(overlay_dir)
        names = {d["metadata"]["name"] for d in docs if d["kind"] == "ValidatingPolicy"}
        assert names == expected_policies
        for doc in docs:
            assert doc["apiVersion"] == "policies.kyverno.io/v1"
            assert doc["spec"]["failurePolicy"] == "Fail"
            assert "Deny" in doc["spec"]["validationActions"]
            excluded_ns = doc["spec"]["matchConstraints"]["namespaceSelector"]["matchExpressions"][
                0
            ]["values"]
            assert ("docguard-deps" in excluded_ns) is expect_local_deps_excluded

    eks_img_policy = _find_doc(
        _render_kustomize(KYVERNO_EKS_OVERLAY), "ValidatingPolicy", "restrict-image-registry"
    )
    expr = eks_img_policy["spec"]["validations"][0]["expression"]
    assert "123456789012.dkr.ecr.us-east-1.amazonaws.com/docguard-lab-" in expr
    assert ":latest" in expr
    assert "initContainers" in expr
    assert "ephemeralContainers" in expr
    assert (
        "pods/ephemeralcontainers"
        in eks_img_policy["spec"]["matchConstraints"]["resourceRules"][0]["resources"]
    )

    eks_non_root = _find_doc(
        _render_kustomize(KYVERNO_EKS_OVERLAY),
        "ValidatingPolicy",
        "require-non-root-and-readonly-fs",
    )
    all_exprs = "\n".join(v["expression"] for v in eks_non_root["spec"]["validations"])
    assert "hostPID" in all_exprs
    assert "hostPath" in all_exprs
    assert "initContainers" in all_exprs
    assert "ephemeralContainers" in all_exprs
    assert "capabilities" in all_exprs


def test_failure_mode_5_rigged_fixtures_present() -> None:
    expected_fixtures = [
        "rigged-root-pod.yaml",
        "rigged-no-limits-pod.yaml",
        "rigged-no-cost-center-pod.yaml",
        "rigged-external-image-pod.yaml",
        "rigged-container-root-override-pod.yaml",
        "rigged-init-container-pod.yaml",
    ]
    for name in expected_fixtures:
        path = RIGGED_FIXTURES_DIR / name
        assert path.is_file(), f"Missing Failure Mode #5 fixture: {path}"
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert doc["kind"] == "Pod"


@pytest.mark.skipif(
    os.getenv("DOCGUARD_LIVE_K8S_TEST") != "1",
    reason="Set DOCGUARD_LIVE_K8S_TEST=1 to run live Kyverno admission webhook checks",
)
@pytest.mark.parametrize(
    ("fixture_name", "expected_policy"),
    [
        ("rigged-root-pod.yaml", "require-non-root-and-readonly-fs"),
        ("rigged-no-limits-pod.yaml", "require-resource-requests-limits"),
        ("rigged-no-cost-center-pod.yaml", "require-cost-center-label"),
        ("rigged-external-image-pod.yaml", "restrict-image-registry"),
    ],
)
def test_live_kyverno_rejects_rigged_manifest(fixture_name: str, expected_policy: str) -> None:
    fixture_path = RIGGED_FIXTURES_DIR / fixture_name
    result = subprocess.run(
        ["kubectl", "apply", "--dry-run=server", "-f", str(fixture_path)],
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0, (
        f"Expected Kyverno to reject {fixture_name}, but server accepted it!\n"
        f"stdout={result.stdout}\nstderr={result.stderr}"
    )
    combined = f"{result.stdout}\n{result.stderr}"
    assert expected_policy in combined, (
        f"Expected rejection by policy {expected_policy}, got:\n{combined}"
    )
