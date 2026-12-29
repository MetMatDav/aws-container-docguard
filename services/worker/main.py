"""SQS consumer loop with graceful SIGTERM handling for Spot interruptions."""

from __future__ import annotations

import json
import logging
import os
import signal
import sys
import threading
from typing import Any

from services.shared.models import ExtractionRoute, JobStatus, ModelTelemetry
from services.shared.storage import (
    BlobStore,
    JobConflictError,
    JobQueue,
    JobStore,
    RuntimeSettings,
    build_aws_backends,
)
from services.shared.validator import parse_llm_invoice_json, validate_invoice
from services.worker.bedrock_client import (
    DEFAULT_BEDROCK_MODEL_ID,
    DEFAULT_MAX_TOKENS,
    BedrockConverseClient,
    InvoiceModelClient,
    ShutdownInterruptedError,
    StubModelClient,
)
from services.worker.pdf_extract import extract_text_local, render_pdf_pages_to_png

logger = logging.getLogger("docguard.worker")

TERMINAL_OR_REVIEW_STATES = frozenset(
    {
        JobStatus.APPROVED_AUTO,
        JobStatus.NEEDS_REVIEW,
        JobStatus.APPROVED_HUMAN,
        JobStatus.REJECTED,
        JobStatus.FAILED,
    }
)


def process_sqs_message(
    message: dict[str, Any],
    *,
    store: JobStore,
    blobs: BlobStore,
    queue: JobQueue,
    model_client: InvoiceModelClient,
    route: ExtractionRoute = ExtractionRoute.ROUTE_A_OCR,
    shutdown_event: threading.Event | None = None,
) -> JobStatus | None:
    """Process one SQS message idempotently and enforce the deterministic gate.

    Returns the resulting JobStatus, or None if the message was skipped or
    released due to a graceful Spot shutdown signal.
    """
    receipt_handle = str(message["ReceiptHandle"])
    try:
        body = json.loads(message["Body"])
        job_id = str(body["job_id"])
    except (KeyError, ValueError, TypeError) as exc:
        logger.error("Malformed SQS message body; deleting poison payload: %s", exc)
        queue.delete_message(receipt_handle)
        return None

    # Claim job atomically: QUEUED -> PROCESSING.
    claimed = store.transition_to_processing(job_id)
    if not claimed:
        existing = store.get_job(job_id)
        if existing is None or existing.status in TERMINAL_OR_REVIEW_STATES:
            # Redelivery of an already completed or missing job: delete without overwriting.
            logger.info(
                "Skipping redelivered job %s (status=%s); deleting duplicate message",
                job_id,
                existing.status.value if existing else "MISSING",
            )
            queue.delete_message(receipt_handle)
        else:
            logger.info("Job %s already being processed by another worker; skipping", job_id)
        return None

    job = store.get_job(job_id)
    if job is None:
        queue.delete_message(receipt_handle)
        return None

    try:
        pdf_bytes = blobs.get_pdf(job.s3_key)

        # Spot interruption check before invoking external Bedrock API.
        if shutdown_event is not None and shutdown_event.is_set():
            logger.warning(
                "Shutdown requested before inference; releasing job %s to QUEUED", job_id
            )
            store.release_to_queued(job_id)
            return None

        extracted_text = ""
        page_pngs: list[bytes] | None = None
        if route == ExtractionRoute.ROUTE_A_OCR:
            local = extract_text_local(pdf_bytes, ocr_fallback=True)
            extracted_text = local.text
        elif route == ExtractionRoute.ROUTE_B_PDF:
            # Read embedded text (no OCR) solely for deterministic anti-injection scanning.
            local = extract_text_local(pdf_bytes, ocr_fallback=False)
            extracted_text = local.text
        elif route == ExtractionRoute.ROUTE_B_PNG:
            local = extract_text_local(pdf_bytes, ocr_fallback=False)
            extracted_text = local.text
            page_pngs = render_pdf_pages_to_png(pdf_bytes)

        # Also provide OCR text when running StubModelClient on image-only PDFs in Route B.
        if isinstance(model_client, StubModelClient) and not extracted_text:
            extracted_text = extract_text_local(pdf_bytes, ocr_fallback=True).text

        model_result = model_client.extract_invoice(
            route=route,
            pdf_bytes=pdf_bytes,
            extracted_text=extracted_text,
            page_pngs=page_pngs,
        )

        extraction, parse_findings = parse_llm_invoice_json(model_result.raw_text)
        validation = validate_invoice(
            extraction,
            raw_source_text=extracted_text,
            prior_findings=parse_findings,
        )
        telemetry = ModelTelemetry(
            model_id=model_result.model_id,
            route=model_result.route,
            input_tokens=model_result.input_tokens,
            output_tokens=model_result.output_tokens,
            latency_ms=model_result.latency_ms,
            estimated_cost_usd=model_result.estimated_cost_usd,
        )

        updated = store.record_worker_result(
            job_id,
            status=validation.decision,
            extraction=extraction,
            validation=validation,
            telemetry=telemetry,
        )
        queue.delete_message(receipt_handle)
        logger.info(
            "Processed job %s -> %s (model=%s, route=%s, cost=$%s)",
            job_id,
            updated.status.value,
            telemetry.model_id,
            telemetry.route.value,
            telemetry.estimated_cost_usd,
        )
        return updated.status

    except ShutdownInterruptedError:
        logger.warning(
            "Shutdown interrupted in-flight inference for job %s; releasing to QUEUED", job_id
        )
        store.release_to_queued(job_id)
        return None
    except JobConflictError:
        logger.warning("State conflict updating job %s; leaving without overwrite", job_id)
        return None
    except ValueError as exc:
        # Unparseable LLM output -> deterministic FAILED state and delete message.
        logger.error("Unparseable extraction output for job %s: %s", job_id, exc)
        store.record_worker_result(
            job_id,
            status=JobStatus.FAILED,
            error_message=str(exc),
        )
        queue.delete_message(receipt_handle)
        return JobStatus.FAILED
    except Exception:
        # Transient error: release job back to QUEUED so SQS retries (up to DLQ).
        logger.exception("Transient worker failure for job %s; releasing to QUEUED", job_id)
        store.release_to_queued(job_id)
        return None


def build_model_client_from_env(
    shutdown_event: threading.Event | None = None,
) -> tuple[InvoiceModelClient, ExtractionRoute]:
    mode = os.environ.get("BEDROCK_MODE", "stub").strip().lower()
    route_raw = os.environ.get("DOCGUARD_ROUTE", ExtractionRoute.ROUTE_B_PDF.value).strip().lower()
    route = ExtractionRoute(route_raw)

    if mode == "stub":
        stub_latency_ms = int(os.environ.get("STUB_LATENCY_MS", "0"))
        return (
            StubModelClient(
                simulated_latency_ms=stub_latency_ms,
                shutdown_event=shutdown_event,
            ),
            route,
        )
    if mode == "bedrock":
        model_id = os.environ.get("BEDROCK_MODEL_ID", DEFAULT_BEDROCK_MODEL_ID)
        region = os.environ.get("AWS_REGION", "us-east-1")
        max_tokens = int(os.environ.get("BEDROCK_MAX_TOKENS", str(DEFAULT_MAX_TOKENS)))
        return (
            BedrockConverseClient(model_id=model_id, region_name=region, max_tokens=max_tokens),
            route,
        )
    raise ValueError(f"Unsupported BEDROCK_MODE '{mode}'; expected 'stub' or 'bedrock'")


def run_worker_loop(
    *,
    store: JobStore,
    blobs: BlobStore,
    queue: JobQueue,
    model_client: InvoiceModelClient,
    route: ExtractionRoute,
    shutdown_event: threading.Event,
    poll_wait_seconds: int = 10,
) -> None:
    logger.info("Worker started (route=%s)", route.value)
    while not shutdown_event.is_set():
        messages = queue.receive_messages(max_messages=1, wait_seconds=poll_wait_seconds)
        for msg in messages:
            if shutdown_event.is_set():
                break
            process_sqs_message(
                msg,
                store=store,
                blobs=blobs,
                queue=queue,
                model_client=model_client,
                route=route,
                shutdown_event=shutdown_event,
            )
    logger.info("Worker shutdown complete")


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    shutdown_event = threading.Event()

    def _handle_signal(signum: int, _frame: Any) -> None:
        logger.warning("Received signal %s; initiating graceful Spot shutdown", signum)
        shutdown_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    settings = RuntimeSettings.from_env()
    store, blobs, queue = build_aws_backends(settings)
    model_client, route = build_model_client_from_env(shutdown_event=shutdown_event)
    poll_wait = int(os.environ.get("SQS_WAIT_SECONDS", "10"))

    run_worker_loop(
        store=store,
        blobs=blobs,
        queue=queue,
        model_client=model_client,
        route=route,
        shutdown_event=shutdown_event,
        poll_wait_seconds=poll_wait,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
