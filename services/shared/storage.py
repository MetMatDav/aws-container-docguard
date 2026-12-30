"""AWS S3, SQS, and DynamoDB storage adapters plus in-memory test doubles.

Uses boto3 DynamoDB Table resource (native Python types + Decimal) and
Key/Attr condition builders so state-machine transitions are atomic.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, Protocol

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.config import Config

from services.shared.models import (
    DEFAULT_MAX_PDF_BYTES,
    DEFAULT_MAX_PDF_PAGES,
    InvoiceExtraction,
    JobRecord,
    JobStatus,
    ModelTelemetry,
    ValidationResult,
    utc_now_iso,
)
from services.shared.state_machine import InvalidStateTransitionError, assert_transition

STATUS_GSI_NAME = "status-created_at-index"


class JobConflictError(Exception):
    """Raised when an atomic DynamoDB condition fails (duplicate or stale state)."""


class JobNotFoundError(Exception):
    """Raised when a requested job_id does not exist."""


class BlobStore(Protocol):
    def put_pdf(self, key: str, data: bytes) -> None: ...
    def get_pdf(self, key: str, *, max_bytes: int = DEFAULT_MAX_PDF_BYTES) -> bytes: ...


class JobQueue(Protocol):
    def enqueue_job(self, job_id: str) -> str: ...
    def receive_messages(
        self, max_messages: int = 1, wait_seconds: int = 10
    ) -> list[dict[str, Any]]: ...
    def delete_message(self, receipt_handle: str) -> None: ...
    def change_message_visibility(self, receipt_handle: str, visibility_timeout: int) -> None: ...


class JobStore(Protocol):
    def create_job(self, job: JobRecord) -> JobRecord: ...
    def get_job(self, job_id: str) -> JobRecord | None: ...
    def list_jobs(self, status: JobStatus | None = None, limit: int = 50) -> list[JobRecord]: ...
    def transition_to_processing(
        self, job_id: str, *, lease_token: str | None = None, lease_seconds: int = 75
    ) -> bool: ...
    def release_to_queued(self, job_id: str, *, lease_token: str | None = None) -> bool: ...
    def record_worker_result(
        self,
        job_id: str,
        *,
        status: JobStatus,
        extraction: InvoiceExtraction | None = None,
        validation: ValidationResult | None = None,
        telemetry: ModelTelemetry | None = None,
        error_message: str | None = None,
        lease_token: str | None = None,
    ) -> JobRecord: ...
    def record_human_review(
        self,
        job_id: str,
        *,
        decision: Literal[JobStatus.APPROVED_HUMAN, JobStatus.REJECTED],
        reviewer_notes: str | None = None,
        reviewed_by: str | None = None,
    ) -> JobRecord: ...


def _to_ddb_safe(value: Any) -> Any:
    """Recursively convert Pydantic model dumps into DynamoDB-safe Python types."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _to_ddb_safe(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_to_ddb_safe(v) for v in value]
    return value


def _record_to_item(job: JobRecord) -> dict[str, Any]:
    raw = job.model_dump(mode="python")
    # Convert enums to plain strings for DynamoDB compatibility.
    raw["status"] = job.status.value
    if job.validation is not None:
        raw["validation"]["decision"] = job.validation.decision.value
    if job.telemetry is not None:
        raw["telemetry"]["route"] = job.telemetry.route.value
    return _to_ddb_safe(raw)


class S3BlobStore:
    def __init__(self, bucket: str, *, client: Any | None = None) -> None:
        self._bucket = bucket
        self._client = client or boto3.client(
            "s3",
            config=Config(retries={"total_max_attempts": 3, "mode": "adaptive"}),
        )

    def put_pdf(self, key: str, data: bytes) -> None:
        checksum_b64 = base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")
        self._client.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=data,
            ContentType="application/pdf",
            IfNoneMatch="*",
            ChecksumAlgorithm="SHA256",
            ChecksumSHA256=checksum_b64,
        )

    def get_pdf(self, key: str, *, max_bytes: int = DEFAULT_MAX_PDF_BYTES) -> bytes:
        response = self._client.get_object(Bucket=self._bucket, Key=key)
        with response["Body"] as body:
            data = bytes(body.read(max_bytes + 1))
        if len(data) > max_bytes:
            raise ValueError(
                f"S3 object {key} exceeds maximum allowed PDF size of {max_bytes} bytes"
            )
        return data


class SQSJobQueue:
    def __init__(self, queue_url: str, *, client: Any | None = None) -> None:
        self._queue_url = queue_url
        self._client = client or boto3.client(
            "sqs",
            config=Config(retries={"total_max_attempts": 3, "mode": "adaptive"}),
        )

    def enqueue_job(self, job_id: str) -> str:
        resp = self._client.send_message(
            QueueUrl=self._queue_url,
            MessageBody=json.dumps({"job_id": job_id}),
        )
        return str(resp["MessageId"])

    def receive_messages(
        self, max_messages: int = 1, wait_seconds: int = 10
    ) -> list[dict[str, Any]]:
        resp = self._client.receive_message(
            QueueUrl=self._queue_url,
            MaxNumberOfMessages=max_messages,
            WaitTimeSeconds=wait_seconds,
            AttributeNames=["ApproximateReceiveCount"],
        )
        return list(resp.get("Messages", []))

    def delete_message(self, receipt_handle: str) -> None:
        self._client.delete_message(
            QueueUrl=self._queue_url,
            ReceiptHandle=receipt_handle,
        )

    def change_message_visibility(self, receipt_handle: str, visibility_timeout: int) -> None:
        self._client.change_message_visibility(
            QueueUrl=self._queue_url,
            ReceiptHandle=receipt_handle,
            VisibilityTimeout=visibility_timeout,
        )


class DynamoJobStore:
    def __init__(self, table_name: str, *, resource: Any | None = None) -> None:
        self._resource = resource or boto3.resource(
            "dynamodb",
            config=Config(retries={"total_max_attempts": 3, "mode": "adaptive"}),
        )
        self._table = self._resource.Table(table_name)

    def create_job(self, job: JobRecord) -> JobRecord:
        item = _record_to_item(job)
        # Use conditional UpdateItem (matching attribute-scoped API IAM without PutItem)
        # so an API role cannot blindly replace an existing item's worker attributes.
        set_parts: list[str] = []
        expr_names: dict[str, str] = {}
        expr_values: dict[str, Any] = {}
        for idx, (attr_name, attr_val) in enumerate(item.items()):
            if attr_name == "job_id":
                continue
            name_key = f"#a{idx}"
            val_key = f":v{idx}"
            expr_names[name_key] = attr_name
            expr_values[val_key] = attr_val
            set_parts.append(f"{name_key} = {val_key}")
        try:
            self._table.update_item(
                Key={"job_id": job.job_id},
                UpdateExpression="SET " + ", ".join(set_parts),
                ExpressionAttributeNames=expr_names,
                ExpressionAttributeValues=expr_values,
                ConditionExpression=Attr("job_id").not_exists(),
                ReturnValues="NONE",
            )
        except self._table.meta.client.exceptions.ConditionalCheckFailedException as exc:
            raise JobConflictError(f"Job {job.job_id} already exists") from exc
        return job

    def get_job(self, job_id: str) -> JobRecord | None:
        resp = self._table.get_item(Key={"job_id": job_id})
        item = resp.get("Item")
        if not item:
            return None
        return JobRecord.model_validate(item)

    def list_jobs(self, status: JobStatus | None = None, limit: int = 50) -> list[JobRecord]:
        if status is not None:
            resp = self._table.query(
                IndexName=STATUS_GSI_NAME,
                KeyConditionExpression=Key("status").eq(status.value),
                ScanIndexForward=False,
                Limit=limit,
            )
            items = resp.get("Items", [])
        else:
            resp = self._table.scan(Limit=limit)
            items = sorted(
                resp.get("Items", []),
                key=lambda item: str(item.get("created_at", "")),
                reverse=True,
            )[:limit]
        return [JobRecord.model_validate(item) for item in items]

    def transition_to_processing(
        self, job_id: str, *, lease_token: str | None = None, lease_seconds: int = 75
    ) -> bool:
        now = datetime.now(UTC)
        now_iso = now.isoformat(timespec="microseconds")
        lease_expires_at = (now + timedelta(seconds=lease_seconds)).isoformat(
            timespec="microseconds"
        )
        token = lease_token or str(uuid.uuid4())
        try:
            self._table.update_item(
                Key={"job_id": job_id},
                UpdateExpression=(
                    "SET #s = :processing, updated_at = :now, "
                    "lease_expires_at = :lease_exp, lease_token = :token"
                ),
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={
                    ":processing": JobStatus.PROCESSING.value,
                    ":now": now_iso,
                    ":lease_exp": lease_expires_at,
                    ":token": token,
                },
                ConditionExpression=(
                    Attr("status").eq(JobStatus.QUEUED.value)
                    | (
                        Attr("status").eq(JobStatus.PROCESSING.value)
                        & (
                            Attr("lease_expires_at").not_exists()
                            | Attr("lease_expires_at").lt(now_iso)
                        )
                    )
                ),
                ReturnValues="NONE",
            )
            return True
        except self._table.meta.client.exceptions.ConditionalCheckFailedException:
            return False

    def release_to_queued(self, job_id: str, *, lease_token: str | None = None) -> bool:
        condition = Attr("status").eq(JobStatus.PROCESSING.value)
        if lease_token is not None:
            condition = condition & Attr("lease_token").eq(lease_token)
        try:
            self._table.update_item(
                Key={"job_id": job_id},
                UpdateExpression=(
                    "SET #s = :queued, updated_at = :now REMOVE lease_expires_at, lease_token"
                ),
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={
                    ":queued": JobStatus.QUEUED.value,
                    ":now": utc_now_iso(),
                },
                ConditionExpression=condition,
                ReturnValues="NONE",
            )
            return True
        except self._table.meta.client.exceptions.ConditionalCheckFailedException:
            return False

    def record_worker_result(
        self,
        job_id: str,
        *,
        status: JobStatus,
        extraction: InvoiceExtraction | None = None,
        validation: ValidationResult | None = None,
        telemetry: ModelTelemetry | None = None,
        error_message: str | None = None,
        lease_token: str | None = None,
    ) -> JobRecord:
        assert_transition(JobStatus.PROCESSING, status, actor="worker")

        set_parts = ["#s = :status", "updated_at = :now"]
        values: dict[str, Any] = {
            ":status": status.value,
            ":now": utc_now_iso(),
        }
        if extraction is not None:
            set_parts.append("extraction = :extraction")
            values[":extraction"] = _to_ddb_safe(extraction.model_dump(mode="python"))
        if validation is not None:
            val_dict = validation.model_dump(mode="python")
            val_dict["decision"] = validation.decision.value
            set_parts.append("validation = :validation")
            values[":validation"] = _to_ddb_safe(val_dict)
        if telemetry is not None:
            tel_dict = telemetry.model_dump(mode="python")
            tel_dict["route"] = telemetry.route.value
            set_parts.append("telemetry = :telemetry")
            values[":telemetry"] = _to_ddb_safe(tel_dict)
        if error_message is not None:
            set_parts.append("error_message = :error_message")
            values[":error_message"] = error_message

        condition = Attr("status").eq(JobStatus.PROCESSING.value)
        if lease_token is not None:
            condition = condition & Attr("lease_token").eq(lease_token)

        try:
            self._table.update_item(
                Key={"job_id": job_id},
                UpdateExpression="SET "
                + ", ".join(set_parts)
                + " REMOVE lease_expires_at, lease_token",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues=values,
                ConditionExpression=condition,
                ReturnValues="NONE",
            )
        except self._table.meta.client.exceptions.ConditionalCheckFailedException as exc:
            raise JobConflictError(
                f"Job {job_id} is not in PROCESSING state or lease expired; refusing overwrite"
            ) from exc

        updated = self.get_job(job_id)
        if updated is None:
            raise JobNotFoundError(f"Job {job_id} disappeared after worker update")
        return updated

    def record_human_review(
        self,
        job_id: str,
        *,
        decision: Literal[JobStatus.APPROVED_HUMAN, JobStatus.REJECTED],
        reviewer_notes: str | None = None,
        reviewed_by: str | None = None,
    ) -> JobRecord:
        assert_transition(JobStatus.NEEDS_REVIEW, decision, actor="human")

        now = utc_now_iso()
        set_parts = ["#s = :decision", "updated_at = :now", "reviewed_at = :now"]
        values: dict[str, Any] = {":decision": decision.value, ":now": now}
        if reviewer_notes:
            set_parts.append("reviewer_notes = :notes")
            values[":notes"] = reviewer_notes
        if reviewed_by is not None:
            set_parts.append("reviewed_by = :reviewed_by")
            values[":reviewed_by"] = reviewed_by

        condition = Attr("status").eq(JobStatus.NEEDS_REVIEW.value)
        if reviewed_by is not None:
            condition = (
                condition & Attr("submitted_by").exists() & Attr("submitted_by").ne(reviewed_by)
            )

        try:
            self._table.update_item(
                Key={"job_id": job_id},
                UpdateExpression="SET " + ", ".join(set_parts),
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues=values,
                ConditionExpression=condition,
                ReturnValues="NONE",
            )
        except self._table.meta.client.exceptions.ConditionalCheckFailedException as exc:
            existing = self.get_job(job_id)
            if existing is None:
                raise JobNotFoundError(f"Job {job_id} not found") from exc
            if reviewed_by is not None and existing.submitted_by is None:
                raise JobConflictError(
                    "Job lacks a verified submitter and cannot be approved"
                ) from exc
            if reviewed_by is not None and existing.submitted_by == reviewed_by:
                raise JobConflictError("Uploaders cannot self-approve their own jobs") from exc
            raise JobConflictError(
                f"Job {job_id} is in state {existing.status.value}, not NEEDS_REVIEW"
            ) from exc

        updated = self.get_job(job_id)
        if updated is None:
            raise JobNotFoundError(f"Job {job_id} disappeared after human review")
        return updated


class InMemoryBlobStore:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def put_pdf(self, key: str, data: bytes) -> None:
        self.objects[key] = data

    def get_pdf(self, key: str, *, max_bytes: int = DEFAULT_MAX_PDF_BYTES) -> bytes:
        data = self.objects[key]
        if len(data) > max_bytes:
            raise ValueError(
                f"S3 object {key} exceeds maximum allowed PDF size of {max_bytes} bytes"
            )
        return data


class InMemoryJobQueue:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.visibility_updates: list[tuple[str, int]] = []
        self._counter = 0

    def enqueue_job(self, job_id: str) -> str:
        self._counter += 1
        msg_id = f"msg-{self._counter}"
        self.messages.append(
            {
                "MessageId": msg_id,
                "ReceiptHandle": f"rh-{self._counter}",
                "Body": json.dumps({"job_id": job_id}),
                "Attributes": {"ApproximateReceiveCount": "1"},
            }
        )
        return msg_id

    def receive_messages(
        self, max_messages: int = 1, wait_seconds: int = 10
    ) -> list[dict[str, Any]]:
        del wait_seconds
        return list(self.messages[:max_messages])

    def delete_message(self, receipt_handle: str) -> None:
        self.messages = [m for m in self.messages if m["ReceiptHandle"] != receipt_handle]

    def change_message_visibility(self, receipt_handle: str, visibility_timeout: int) -> None:
        self.visibility_updates.append((receipt_handle, visibility_timeout))


class InMemoryJobStore:
    def __init__(self) -> None:
        self.jobs: dict[str, JobRecord] = {}

    def create_job(self, job: JobRecord) -> JobRecord:
        if job.job_id in self.jobs:
            raise JobConflictError(f"Job {job.job_id} already exists")
        self.jobs[job.job_id] = job.model_copy(deep=True)
        return job

    def get_job(self, job_id: str) -> JobRecord | None:
        job = self.jobs.get(job_id)
        return job.model_copy(deep=True) if job else None

    def list_jobs(self, status: JobStatus | None = None, limit: int = 50) -> list[JobRecord]:
        items = list(self.jobs.values())
        if status is not None:
            items = [j for j in items if j.status == status]
        items.sort(key=lambda j: j.created_at, reverse=True)
        return [j.model_copy(deep=True) for j in items[:limit]]

    def transition_to_processing(
        self, job_id: str, *, lease_token: str | None = None, lease_seconds: int = 75
    ) -> bool:
        job = self.jobs.get(job_id)
        if job is None:
            return False
        now = datetime.now(UTC)
        now_iso = now.isoformat(timespec="microseconds")
        can_claim = job.status == JobStatus.QUEUED or (
            job.status == JobStatus.PROCESSING
            and (job.lease_expires_at is None or job.lease_expires_at < now_iso)
        )
        if not can_claim:
            return False
        job.status = JobStatus.PROCESSING
        job.updated_at = now_iso
        job.lease_expires_at = (now + timedelta(seconds=lease_seconds)).isoformat(
            timespec="microseconds"
        )
        job.lease_token = lease_token or str(uuid.uuid4())
        return True

    def release_to_queued(self, job_id: str, *, lease_token: str | None = None) -> bool:
        job = self.jobs.get(job_id)
        if job is None or job.status != JobStatus.PROCESSING:
            return False
        if lease_token is not None and job.lease_token != lease_token:
            return False
        job.status = JobStatus.QUEUED
        job.updated_at = utc_now_iso()
        job.lease_expires_at = None
        job.lease_token = None
        return True

    def record_worker_result(
        self,
        job_id: str,
        *,
        status: JobStatus,
        extraction: InvoiceExtraction | None = None,
        validation: ValidationResult | None = None,
        telemetry: ModelTelemetry | None = None,
        error_message: str | None = None,
        lease_token: str | None = None,
    ) -> JobRecord:
        assert_transition(JobStatus.PROCESSING, status, actor="worker")
        job = self.jobs.get(job_id)
        if job is None or job.status != JobStatus.PROCESSING:
            raise JobConflictError(f"Job {job_id} is not in PROCESSING state")
        if lease_token is not None and job.lease_token != lease_token:
            raise JobConflictError(f"Job {job_id} lease_token mismatch")
        job.status = status
        job.updated_at = utc_now_iso()
        job.extraction = extraction
        job.validation = validation
        job.telemetry = telemetry
        job.error_message = error_message
        job.lease_expires_at = None
        job.lease_token = None
        return job.model_copy(deep=True)

    def record_human_review(
        self,
        job_id: str,
        *,
        decision: Literal[JobStatus.APPROVED_HUMAN, JobStatus.REJECTED],
        reviewer_notes: str | None = None,
        reviewed_by: str | None = None,
    ) -> JobRecord:
        try:
            assert_transition(JobStatus.NEEDS_REVIEW, decision, actor="human")
        except InvalidStateTransitionError as exc:
            raise JobConflictError(str(exc)) from exc

        job = self.jobs.get(job_id)
        if job is None:
            raise JobNotFoundError(f"Job {job_id} not found")
        if job.status != JobStatus.NEEDS_REVIEW:
            raise JobConflictError(f"Job {job_id} is in state {job.status.value}, not NEEDS_REVIEW")
        if reviewed_by is not None:
            if job.submitted_by is None:
                raise JobConflictError("Job lacks a verified submitter and cannot be approved")
            if job.submitted_by == reviewed_by:
                raise JobConflictError("Uploaders cannot self-approve their own jobs")
        now = utc_now_iso()
        job.status = decision
        job.updated_at = now
        job.reviewed_at = now
        job.reviewer_notes = reviewer_notes
        job.reviewed_by = reviewed_by
        return job.model_copy(deep=True)


@dataclass(frozen=True)
class RuntimeSettings:
    aws_region: str
    aws_endpoint_url: str | None
    s3_bucket: str
    sqs_queue_url: str
    ddb_table: str
    max_pdf_bytes: int
    max_pdf_pages: int

    @classmethod
    def from_env(cls) -> RuntimeSettings:
        return cls(
            aws_region=os.environ.get("AWS_REGION", "us-east-1"),
            aws_endpoint_url=os.environ.get("AWS_ENDPOINT_URL") or None,
            s3_bucket=os.environ.get("DOCGUARD_S3_BUCKET", "docguard-lab-uploads"),
            sqs_queue_url=os.environ.get(
                "DOCGUARD_SQS_QUEUE_URL",
                "http://localstack:4566/000000000000/docguard-lab-jobs",
            ),
            ddb_table=os.environ.get("DOCGUARD_DDB_TABLE", "docguard-lab-jobs"),
            max_pdf_bytes=int(os.environ.get("DOCGUARD_MAX_PDF_BYTES", str(DEFAULT_MAX_PDF_BYTES))),
            max_pdf_pages=int(os.environ.get("DOCGUARD_MAX_PDF_PAGES", str(DEFAULT_MAX_PDF_PAGES))),
        )


def build_aws_backends(
    settings: RuntimeSettings | None = None,
) -> tuple[DynamoJobStore, S3BlobStore, SQSJobQueue]:
    cfg = settings or RuntimeSettings.from_env()
    retry_cfg = Config(retries={"total_max_attempts": 3, "mode": "adaptive"})
    session = boto3.Session(region_name=cfg.aws_region)
    kwargs: dict[str, Any] = {"config": retry_cfg}
    if cfg.aws_endpoint_url:
        kwargs["endpoint_url"] = cfg.aws_endpoint_url

    ddb_resource = session.resource("dynamodb", **kwargs)
    s3_client = session.client("s3", **kwargs)
    sqs_client = session.client("sqs", **kwargs)

    return (
        DynamoJobStore(cfg.ddb_table, resource=ddb_resource),
        S3BlobStore(cfg.s3_bucket, client=s3_client),
        SQSJobQueue(cfg.sqs_queue_url, client=sqs_client),
    )
