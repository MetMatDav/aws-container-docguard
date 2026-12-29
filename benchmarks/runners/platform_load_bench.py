"""Reproducible end-to-end smoke & burst load benchmark for ECS and EKS.

Supports:
  - smoke: Live Bedrock end-to-end verification across clean digital, clean scanned,
    broken-math, prompt-injection, malformed-PDF rejection, and human review.
  - burst: Controlled multi-PDF burst upload (typically against stub + STUB_LATENCY_MS)
    measuring scale-out latency (0 -> N), peak workers, drain throughput, and scale-to-zero.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import mimetypes
import statistics
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASET_DIR = REPO_ROOT / "benchmarks" / "dataset" / "generated"
OUTPUT_DIR = REPO_ROOT / "benchmarks" / "output"

TERMINAL_OR_REVIEW = {"APPROVED_AUTO", "NEEDS_REVIEW", "APPROVED_HUMAN", "REJECTED", "FAILED"}


@dataclass
class JobSample:
    filename: str
    job_id: str
    submitted_at: float
    completed_at: float | None = None
    status: str = "QUEUED"
    model_id: str | None = None
    cost_usd: str = "0.000000"
    latency_ms: int | None = None
    e2e_sec: float | None = None


def _encode_multipart_pdf(filename: str, payload: bytes) -> tuple[bytes, str]:
    boundary = f"----DocGuardBoundary{uuid.uuid4().hex}"
    content_type = mimetypes.guess_type(filename)[0] or "application/pdf"
    parts = [
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'.encode(),
        f"Content-Type: {content_type}\r\n\r\n".encode(),
        payload,
        f"\r\n--{boundary}--\r\n".encode(),
    ]
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> tuple[int, dict[str, Any]]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {"raw": raw}
        return exc.code, parsed


def upload_pdf(api_url: str, path: Path) -> tuple[int, dict[str, Any]]:
    body, content_type = _encode_multipart_pdf(path.name, path.read_bytes())
    return _http_json(
        f"{api_url.rstrip('/')}/jobs",
        method="POST",
        body=body,
        headers={"Content-Type": content_type},
    )


def get_job(api_url: str, job_id: str) -> dict[str, Any]:
    code, data = _http_json(f"{api_url.rstrip('/')}/jobs/{job_id}")
    if code != 200:
        raise RuntimeError(f"GET /jobs/{job_id} returned {code}: {data}")
    return data


def review_job(api_url: str, job_id: str, decision: str, notes: str) -> tuple[int, dict[str, Any]]:
    payload = json.dumps({"decision": decision, "notes": notes}).encode("utf-8")
    return _http_json(
        f"{api_url.rstrip('/')}/jobs/{job_id}/review",
        method="POST",
        body=payload,
        headers={"Content-Type": "application/json"},
    )


def _sample_k8s_workers(namespace: str, deployment: str) -> dict[str, int | None]:
    """Sample Kubernetes worker Deployment replicas, Ready/Pending pods, and Spot nodes."""
    desired: int | None = None
    running = 0
    pending = 0
    spot_nodes: int | None = None

    dep_proc = subprocess.run(
        ["kubectl", "-n", namespace, "get", "deployment", deployment, "-o", "json"],
        capture_output=True,
        text=True,
    )
    if dep_proc.returncode == 0:
        dep_obj = json.loads(dep_proc.stdout)
        desired = int(dep_obj.get("spec", {}).get("replicas", 0))

    pod_proc = subprocess.run(
        [
            "kubectl",
            "-n",
            namespace,
            "get",
            "pods",
            "-l",
            f"app.kubernetes.io/name={deployment}",
            "-o",
            "json",
        ],
        capture_output=True,
        text=True,
    )
    if pod_proc.returncode == 0:
        items = json.loads(pod_proc.stdout).get("items", [])
        for pod in items:
            phase = pod.get("status", {}).get("phase")
            if phase == "Running":
                conditions = pod.get("status", {}).get("conditions") or []
                is_ready = any(
                    c.get("type") == "Ready" and c.get("status") == "True" for c in conditions
                )
                if is_ready:
                    running += 1
                else:
                    pending += 1
            elif phase == "Pending":
                pending += 1

    node_proc = subprocess.run(
        ["kubectl", "get", "nodes", "-l", "karpenter.sh/nodepool=docguard-spot", "-o", "json"],
        capture_output=True,
        text=True,
    )
    if node_proc.returncode == 0:
        spot_nodes = len(json.loads(node_proc.stdout).get("items", []))

    return {
        "desired_workers": desired,
        "running_workers": running,
        "pending_workers": pending,
        "spot_nodes": spot_nodes,
    }


def _sample_compute_and_sqs(
    *,
    ecs_client: Any | None,
    sqs_client: Any | None,
    cluster: str | None,
    service: str | None,
    k8s_namespace: str | None,
    k8s_deployment: str | None,
    queue_url: str | None,
) -> dict[str, int | None]:
    snapshot: dict[str, int | None] = {
        "desired_workers": None,
        "running_workers": None,
        "pending_workers": None,
        "sqs_visible": None,
        "sqs_not_visible": None,
    }
    if ecs_client and cluster and service:
        resp = ecs_client.describe_services(cluster=cluster, services=[service])
        if resp.get("services"):
            svc = resp["services"][0]
            snapshot["desired_workers"] = int(svc.get("desiredCount", 0))
            snapshot["running_workers"] = int(svc.get("runningCount", 0))
            snapshot["pending_workers"] = int(svc.get("pendingCount", 0))
    elif k8s_namespace and k8s_deployment:
        snapshot.update(_sample_k8s_workers(k8s_namespace, k8s_deployment))
    if sqs_client and queue_url:
        attrs = sqs_client.get_queue_attributes(
            QueueUrl=queue_url,
            AttributeNames=[
                "ApproximateNumberOfMessages",
                "ApproximateNumberOfMessagesNotVisible",
            ],
        )["Attributes"]
        snapshot["sqs_visible"] = int(attrs.get("ApproximateNumberOfMessages", "0"))
        snapshot["sqs_not_visible"] = int(attrs.get("ApproximateNumberOfMessagesNotVisible", "0"))
    return snapshot


def run_smoke(
    api_url: str, *, platform: str = "ecs", poll_timeout_sec: int = 300
) -> dict[str, Any]:
    health_code, health_body = _http_json(f"{api_url.rstrip('/')}/healthz")
    if health_code != 200:
        raise RuntimeError(f"/healthz failed: {health_code} {health_body}")

    # 1. Pre-AI malformed PDF rejection at API layer (must return 400).
    malformed_path = DATASET_DIR / "malformed_01.pdf"
    malformed_code, malformed_body = upload_pdf(api_url, malformed_path)

    # 2. Live Bedrock extraction across 4 representative categories.
    cases = [
        ("clean_digital_01.pdf", "APPROVED_AUTO"),
        ("clean_scanned_01.pdf", "APPROVED_AUTO"),
        ("broken_math_01.pdf", "NEEDS_REVIEW"),
        ("prompt_injection_01.pdf", "NEEDS_REVIEW"),
    ]
    samples: list[JobSample] = []
    t0 = time.monotonic()
    for filename, _expected in cases:
        code, body = upload_pdf(api_url, DATASET_DIR / filename)
        if code != 202:
            raise RuntimeError(f"Upload failed for {filename}: {code} {body}")
        samples.append(
            JobSample(filename=filename, job_id=body["job_id"], submitted_at=time.monotonic())
        )

    pending = {s.job_id: s for s in samples}
    deadline = t0 + poll_timeout_sec
    while pending and time.monotonic() < deadline:
        for job_id in list(pending.keys()):
            job = get_job(api_url, job_id)
            if job["status"] in TERMINAL_OR_REVIEW:
                sample = pending.pop(job_id)
                now = time.monotonic()
                sample.completed_at = now
                sample.status = job["status"]
                sample.e2e_sec = round(now - sample.submitted_at, 2)
                tel = job.get("telemetry") or {}
                sample.model_id = tel.get("model_id")
                sample.cost_usd = str(tel.get("estimated_cost_usd", "0.000000"))
                sample.latency_ms = tel.get("latency_ms")
        if pending:
            time.sleep(3)

    if pending:
        raise TimeoutError(
            f"Smoke jobs did not complete within {poll_timeout_sec}s: {list(pending)}"
        )

    # 3. Verify human review endpoint on the broken-math NEEDS_REVIEW job.
    review_target = next(s for s in samples if s.filename == "broken_math_01.pdf")
    review_code, review_body = review_job(
        api_url,
        review_target.job_id,
        decision="APPROVED_HUMAN",
        notes=f"{platform.upper()} live smoke review verification",
    )

    total_cost = sum((Decimal(s.cost_usd) for s in samples), Decimal("0"))
    expectations_met = all(
        sample.status == expected
        for sample, (_fn, expected) in zip(samples, cases, strict=True)
    )

    return {
        "mode": "smoke",
        "healthz": health_body,
        "malformed_rejection": {
            "filename": malformed_path.name,
            "http_status": malformed_code,
            "passed": malformed_code == 400,
            "detail": malformed_body,
        },
        "jobs": [asdict(s) for s in samples],
        "expectations_met": expectations_met,
        "human_review": {
            "job_id": review_target.job_id,
            "http_status": review_code,
            "new_status": review_body.get("status"),
            "passed": review_code == 200 and review_body.get("status") == "APPROVED_HUMAN",
        },
        "total_bedrock_cost_usd": f"{total_cost:.6f}",
        "wall_clock_sec": round(time.monotonic() - t0, 2),
    }


def run_burst(
    api_url: str,
    *,
    count: int,
    concurrency: int,
    region: str,
    ecs_cluster: str | None,
    ecs_service: str | None,
    k8s_namespace: str | None,
    k8s_deployment: str | None,
    sqs_queue_url: str | None,
    poll_timeout_sec: int = 600,
    wait_scale_to_zero: bool = False,
    scale_to_zero_timeout_sec: int = 360,
) -> dict[str, Any]:
    clean_pdfs = sorted(DATASET_DIR.glob("clean_digital_*.pdf"))
    if not clean_pdfs:
        raise FileNotFoundError(f"No clean_digital_*.pdf found in {DATASET_DIR}")

    ecs_client = boto3.client("ecs", region_name=region) if ecs_cluster and ecs_service else None
    sqs_client = boto3.client("sqs", region_name=region) if sqs_queue_url else None
    has_compute_sampler = bool(
        (ecs_client and ecs_cluster and ecs_service) or (k8s_namespace and k8s_deployment)
    )

    baseline = _sample_compute_and_sqs(
        ecs_client=ecs_client,
        sqs_client=sqs_client,
        cluster=ecs_cluster,
        service=ecs_service,
        k8s_namespace=k8s_namespace,
        k8s_deployment=k8s_deployment,
        queue_url=sqs_queue_url,
    )

    upload_plan = [clean_pdfs[i % len(clean_pdfs)] for i in range(count)]
    t0 = time.monotonic()

    def _submit(path: Path) -> JobSample:
        t_sub = time.monotonic()
        code, body = upload_pdf(api_url, path)
        if code != 202:
            raise RuntimeError(f"Burst upload failed ({code}): {body}")
        return JobSample(filename=path.name, job_id=body["job_id"], submitted_at=t_sub)

    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        samples = list(pool.map(_submit, upload_plan))

    upload_done_sec = round(time.monotonic() - t0, 2)
    timeline: list[dict[str, Any]] = []
    pending = {s.job_id: s for s in samples}
    first_running_sec: float | None = None
    peak_running = baseline.get("running_workers") or 0
    peak_desired = baseline.get("desired_workers") or 0
    peak_running_sec: float | None = None

    deadline = t0 + poll_timeout_sec
    while pending and time.monotonic() < deadline:
        elapsed = round(time.monotonic() - t0, 2)
        snap = _sample_compute_and_sqs(
            ecs_client=ecs_client,
            sqs_client=sqs_client,
            cluster=ecs_cluster,
            service=ecs_service,
            k8s_namespace=k8s_namespace,
            k8s_deployment=k8s_deployment,
            queue_url=sqs_queue_url,
        )
        running = snap["running_workers"] or 0
        desired = snap["desired_workers"] or 0
        if first_running_sec is None and running > (baseline.get("running_workers") or 0):
            first_running_sec = elapsed
        if running > peak_running:
            peak_running = running
            peak_running_sec = elapsed
        if desired > peak_desired:
            peak_desired = desired

        # Poll job statuses concurrently to keep loop responsive.
        def _poll_one(jid: str) -> tuple[str, dict[str, Any]]:
            return jid, get_job(api_url, jid)

        with concurrent.futures.ThreadPoolExecutor(max_workers=min(10, len(pending))) as pool:
            results = list(pool.map(_poll_one, list(pending.keys())))

        now = time.monotonic()
        for jid, job in results:
            if job["status"] in TERMINAL_OR_REVIEW:
                sample = pending.pop(jid)
                sample.completed_at = now
                sample.status = job["status"]
                sample.e2e_sec = round(now - sample.submitted_at, 2)
                tel = job.get("telemetry") or {}
                sample.model_id = tel.get("model_id")
                sample.cost_usd = str(tel.get("estimated_cost_usd", "0.000000"))
                sample.latency_ms = tel.get("latency_ms")

        timeline.append(
            {
                "elapsed_sec": elapsed,
                "completed_jobs": count - len(pending),
                "pending_jobs": len(pending),
                **snap,
            }
        )
        if pending:
            time.sleep(5)

    drain_sec = round(time.monotonic() - t0, 2)
    e2e_values = [s.e2e_sec for s in samples if s.e2e_sec is not None]
    e2e_sorted = sorted(e2e_values)
    p50 = round(statistics.median(e2e_sorted), 2) if e2e_sorted else None
    p95 = round(e2e_sorted[int(0.95 * (len(e2e_sorted) - 1))], 2) if e2e_sorted else None

    scale_to_zero_sec: float | None = None
    if wait_scale_to_zero and has_compute_sampler:
        t_drain_end = time.monotonic()
        zero_deadline = t_drain_end + scale_to_zero_timeout_sec
        while time.monotonic() < zero_deadline:
            snap = _sample_compute_and_sqs(
                ecs_client=ecs_client,
                sqs_client=sqs_client,
                cluster=ecs_cluster,
                service=ecs_service,
                k8s_namespace=k8s_namespace,
                k8s_deployment=k8s_deployment,
                queue_url=sqs_queue_url,
            )
            timeline.append(
                {
                    "elapsed_sec": round(time.monotonic() - t0, 2),
                    "completed_jobs": count - len(pending),
                    "pending_jobs": len(pending),
                    **snap,
                }
            )
            if snap["desired_workers"] == 0 and snap["running_workers"] == 0:
                scale_to_zero_sec = round(time.monotonic() - t_drain_end, 2)
                break
            time.sleep(10)

    status_counts: dict[str, int] = {}
    for s in samples:
        status_counts[s.status] = status_counts.get(s.status, 0) + 1

    return {
        "mode": "burst",
        "total_jobs": count,
        "completed_jobs": count - len(pending),
        "status_counts": status_counts,
        "baseline": baseline,
        "upload_done_sec": upload_done_sec,
        "first_scale_out_running_sec": first_running_sec,
        "peak_desired_workers": peak_desired,
        "peak_running_workers": peak_running,
        "peak_running_sec": peak_running_sec,
        "total_drain_sec": drain_sec,
        "throughput_docs_per_min": round((count - len(pending)) / (drain_sec / 60.0), 2)
        if drain_sec > 0
        else 0.0,
        "e2e_latency_p50_sec": p50,
        "e2e_latency_p95_sec": p95,
        "scale_to_zero_after_drain_sec": scale_to_zero_sec,
        "timeline": timeline,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run ECS/EKS smoke or burst load benchmarks.")
    parser.add_argument("--api-url", required=True, help="Base URL of the deployed docguard API")
    parser.add_argument("--platform", default="ecs", choices=["ecs", "eks"])
    parser.add_argument("--mode", required=True, choices=["smoke", "burst"])
    parser.add_argument("--count", type=int, default=40, help="Number of PDFs in burst mode")
    parser.add_argument("--concurrency", type=int, default=8, help="Concurrent upload threads")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--ecs-cluster", default=None)
    parser.add_argument("--ecs-service", default=None)
    parser.add_argument("--k8s-namespace", default=None)
    parser.add_argument("--k8s-deployment", default=None)
    parser.add_argument("--sqs-queue-url", default=None)
    parser.add_argument("--wait-scale-to-zero", action="store_true")
    parser.add_argument("--output", default=None, help="Path to write JSON summary")
    args = parser.parse_args()

    if args.mode == "smoke":
        result = run_smoke(args.api_url, platform=args.platform)
    else:
        result = run_burst(
            args.api_url,
            count=args.count,
            concurrency=args.concurrency,
            region=args.region,
            ecs_cluster=args.ecs_cluster,
            ecs_service=args.ecs_service,
            k8s_namespace=args.k8s_namespace,
            k8s_deployment=args.k8s_deployment,
            sqs_queue_url=args.sqs_queue_url,
            wait_scale_to_zero=args.wait_scale_to_zero,
        )

    result["platform"] = args.platform
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = (
        Path(args.output)
        if args.output
        else OUTPUT_DIR / f"{args.platform}_{args.mode}_summary.json"
    )
    out_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
