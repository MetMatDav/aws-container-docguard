# Architecture Decision Records (ADRs)

Every non-trivial architectural, security, or FinOps decision is recorded here before or as it is implemented.

## Planned ADR Index

| ID | Title | Status | Target Phase |
| --- | --- | --- | --- |
| `0001` | [Why containers (`pymupdf` + `tesseract` + Spot) over Lambda + Textract](0001-containers-over-lambda-and-textract.md) | Accepted | Phase 1 / 2 |
| `0002` | [Ephemeral VPC topology: 1 NAT Gateway (lab) vs. 2 NAT Gateways (prod HA) and free Gateway Endpoints](0002-ephemeral-vpc-nat-topology.md) | Accepted | Phase 3 |
| `0003` | [DynamoDB over Aurora PostgreSQL and Aurora DSQL for job state & audit](0003-dynamodb-over-aurora-postgresql-and-dsql.md) | Accepted | Phase 0 / 1 |
| `0004` | [Bedrock Converse API: Route A (local OCR + text models) vs. Route B (multimodal) and multi-provider selection](0004-bedrock-converse-route-a-vs-route-b.md) | Accepted | Phase 2 |
| `0005` | [Deterministic financial gate (`Decimal`) and human-in-the-loop (`NEEDS_REVIEW`) state machine](0005-deterministic-financial-gate-and-state-machine.md) | Accepted | Phase 1 |
| `0006` | [Amazon ECS (Fargate / Fargate Spot) vs. Amazon EKS (Auto Mode + KEDA + Spot) break-even criteria](0006-ecs-vs-eks-break-even-criteria.md) | Accepted | Phase 5 |
| `0007` | [Kubernetes workload security: EKS Pod Identity, Kyverno admission guardrails, and NetworkPolicies](0007-kubernetes-workload-security-pod-identity-kyverno-networkpolicies.md) | Accepted | Phase 4 |
| `0008` | [Minimal static UI served by `api` container vs. dedicated frontend stack](0008-minimal-static-ui-in-api-container.md) | Accepted | Phase 1 |

## ADR Template (5 Required Sections)

Every ADR file (`docs/adr/NNNN-short-kebab-title.md`) must include:

1. **Status & Date** (`Proposed` | `Accepted` | `Superseded`)
2. **Context** (problem, constraints, budget or security forces)
3. **Decision** (what we chose and exact boundaries)
4. **Alternatives Considered** (rejected options and why)
5. **Consequences & Verification** (trade-offs, cost impact, and the exact test names or evidence files proving the decision)
