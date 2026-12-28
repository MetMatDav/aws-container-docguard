#!/usr/bin/env bash
set -euo pipefail

REGION="${AWS_DEFAULT_REGION:-us-east-1}"
BUCKET="${DOCGUARD_S3_BUCKET:-docguard-lab-uploads}"
DLQ_NAME="${DOCGUARD_SQS_DLQ_NAME:-docguard-lab-jobs-dlq}"
QUEUE_NAME="${DOCGUARD_SQS_QUEUE_NAME:-docguard-lab-jobs}"
TABLE_NAME="${DOCGUARD_DDB_TABLE:-docguard-lab-jobs}"

echo "[localstack-init] Provisioning S3, SQS+DLQ, and DynamoDB in ${REGION}..."

awslocal s3api head-bucket --bucket "${BUCKET}" 2>/dev/null || \
  awslocal s3api create-bucket --bucket "${BUCKET}" --region "${REGION}"

DLQ_URL="$(awslocal sqs create-queue --queue-name "${DLQ_NAME}" --region "${REGION}" --query 'QueueUrl' --output text)"
DLQ_ARN="$(awslocal sqs get-queue-attributes --queue-url "${DLQ_URL}" --attribute-names QueueArn --query 'Attributes.QueueArn' --output text)"

REDRIVE_POLICY="{\\\"deadLetterTargetArn\\\":\\\"${DLQ_ARN}\\\",\\\"maxReceiveCount\\\":\\\"3\\\"}"
awslocal sqs create-queue \
  --queue-name "${QUEUE_NAME}" \
  --region "${REGION}" \
  --attributes "{\"VisibilityTimeout\":\"60\",\"ReceiveMessageWaitTimeSeconds\":\"10\",\"RedrivePolicy\":\"${REDRIVE_POLICY}\"}" >/dev/null

if ! awslocal dynamodb describe-table --table-name "${TABLE_NAME}" --region "${REGION}" >/dev/null 2>&1; then
  awslocal dynamodb create-table \
    --table-name "${TABLE_NAME}" \
    --region "${REGION}" \
    --billing-mode PAY_PER_REQUEST \
    --attribute-definitions \
      AttributeName=job_id,AttributeType=S \
      AttributeName=status,AttributeType=S \
      AttributeName=created_at,AttributeType=S \
    --key-schema AttributeName=job_id,KeyType=HASH \
    --global-secondary-indexes '[{
      "IndexName": "status-created_at-index",
      "KeySchema": [
        {"AttributeName": "status", "KeyType": "HASH"},
        {"AttributeName": "created_at", "KeyType": "RANGE"}
      ],
      "Projection": {"ProjectionType": "ALL"}
    }]' >/dev/null
fi

touch /tmp/localstack-ready
echo "[localstack-init] All local AWS resources ready."
