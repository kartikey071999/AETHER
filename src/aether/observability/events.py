"""Deterministic, validated contracts for operational events."""

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializeAsAny,
    ValidationInfo,
    field_validator,
    model_validator,
)

from aether.communication.messages import AgentId, MessageType
from aether.storage.models import ResultOutcome, TaskStatus, TestVerdict


class EventCategory(StrEnum):
    RUNTIME = "runtime"
    AGENT = "agent"
    COPILOT = "copilot"
    GIT = "git"
    SECURITY = "security"
    TEST = "test"
    RESOURCE = "resource"
    ERROR = "error"
    DECISION = "decision"
    OBJECTIVE = "objective"
    TASK = "task"
    MESSAGE = "message"
    CAPABILITY = "capability"
    REQUIREMENT = "requirement"
    RESEARCH = "research"
    AUTHORIZATION = "authorization"
    PERSONALIZATION = "personalization"
    KNOWLEDGE = "knowledge"
    PROVIDER = "provider"
    WORKFLOW = "workflow"


class EventPayload(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class ObjectiveCreatedPayload(EventPayload):
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    priority: int = Field(default=50, ge=0, le=100)
    completion_criteria: list[str] = Field(default_factory=list)
    parent_objective_id: UUID | None = None
    generated_by_agent: bool = False


class ObjectiveUpdatedPayload(EventPayload):
    changes: dict[str, Any] = Field(min_length=1)
    rationale: str


class ObjectivePriorityChangedPayload(EventPayload):
    from_priority: int = Field(ge=0, le=100)
    to_priority: int = Field(ge=0, le=100)
    reason: str


class ObjectiveBasePriorityChangedPayload(ObjectivePriorityChangedPayload):
    pass


class ObjectiveStatusChangedPayload(EventPayload):
    from_status: str | None = None
    to_status: str
    reason: str | None = None


class TaskCreatedPayload(EventPayload):
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    priority: int = Field(default=50, ge=0, le=100)
    assigned_agent: AgentId | None = None
    objective_id: UUID | None = None
    parent_task_id: UUID | None = None
    requirement_id: UUID | None = None


class TaskPriorityChangedPayload(ObjectivePriorityChangedPayload):
    pass


class TaskEstimatesChangedPayload(EventPayload):
    duration_s: int | None = Field(ge=0)
    ram_mb: int = Field(ge=0)
    disk_mb: int = Field(ge=0)
    cpu_percent: float | None = Field(ge=0, le=100)


class TaskTransitionedPayload(EventPayload):
    from_status: TaskStatus
    to_status: TaskStatus
    reason: str = ""
    details: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class TaskAssignedPayload(EventPayload):
    assigned_agent: AgentId
    previous_agent: AgentId | None = None
    reason: str


class TaskRequirementLinkedPayload(EventPayload):
    requirement_id: UUID
    reason: str = ""


class TaskDependencyPayload(EventPayload):
    depends_on_task_id: UUID


class TaskLeaseAcquiredPayload(EventPayload):
    owner: str
    attempt: int = Field(ge=0)
    expires_at: datetime


class TaskLeaseReleasedPayload(EventPayload):
    owner: str
    final_status: TaskStatus


class TaskLeaseExpiredPayload(EventPayload):
    owner: str | None = None
    expired_at: datetime | None = None


class TaskControlRequestedPayload(EventPayload):
    """A pause, cancel or resume request for one task; ``outcome`` is unset until resolved."""

    task_id: UUID
    action: Literal["pause", "cancel", "resume"]
    requested_by: str = Field(min_length=1, max_length=24)
    reason: str = ""
    outcome: str | None = None


class TaskControlResolvedPayload(TaskControlRequestedPayload):
    """How one request ended (``paused``, ``cancelled``, ``ready``, ``superseded: ...``)."""

    request_event_id: UUID | None = None
    outcome: str = Field(min_length=1)


class TaskOutcomePayload(EventPayload):
    """Final disposition of one task attempt (completed, failed, timed out, interrupted...)."""

    attempt: int | None = Field(default=None, ge=0)
    max_attempts: int | None = Field(default=None, ge=0)
    error: str | None = None
    will_retry: bool | None = None
    reason: str | None = None
    result: dict[str, Any] | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class MessagePublishedPayload(EventPayload):
    message_id: UUID
    source_agent: AgentId
    target_agent: AgentId
    message_type: MessageType


class MessageDeliveredPayload(EventPayload):
    message_id: UUID
    target_agent: AgentId
    message_type: str | None = None
    consumer: str | None = None


class MessageProcessingPayload(MessageDeliveredPayload):
    pass


class MessageRequeuedPayload(MessageDeliveredPayload):
    """``consumer`` is the consumer whose claim was given up."""

    previous_status: str
    reason: str | None = None


class MessageProcessedPayload(MessageDeliveredPayload):
    outcome: str = "processed"


class MessageFailedPayload(MessageDeliveredPayload):
    error: str
    attempt: int = Field(default=1, ge=1)


class SecurityDecisionPayload(EventPayload):
    operation: str
    decision: str
    rationale: str
    scope: dict[str, Any] = Field(default_factory=dict)
    evidence: list[dict[str, Any]] = Field(default_factory=list)


class SecurityOperationBlockedPayload(EventPayload):
    operation: str
    reason: str
    decision_id: UUID | None = None


class ExecutionStartedPayload(EventPayload):
    execution_id: UUID
    operation: str


class ExecutionFinishedPayload(EventPayload):
    execution_id: UUID
    success: bool
    duration_seconds: float = Field(ge=0)
    exit_code: int | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class TestRunFinishedPayload(EventPayload):
    suite: str
    passed: int = Field(ge=0)
    failed: int = Field(ge=0)
    skipped: int = Field(default=0, ge=0)
    duration_seconds: float = Field(ge=0)
    evidence: list[str] = Field(default_factory=list)
    errors: int = Field(default=0, ge=0)
    verdict: TestVerdict | None = None


class TestRunCreatedPayload(EventPayload):
    suite: str = Field(min_length=1, max_length=200)
    capability_id: UUID | None = None
    execution_run_id: UUID | None = None


class TestResultAddedPayload(EventPayload):
    result_id: UUID
    name: str = Field(min_length=1, max_length=500)
    outcome: ResultOutcome
    duration_ms: int | None = Field(default=None, ge=0)


class TestResultsAddedPayload(EventPayload):
    results: list[TestResultAddedPayload] = Field(min_length=1)


class CapabilityStatusChangedPayload(EventPayload):
    capability_id: UUID
    previous_status: str
    status: str
    reason: str


class ResourceMeasuredPayload(EventPayload):
    cpu_percent: float = Field(ge=0, le=100)
    available_ram_bytes: int = Field(ge=0)
    free_disk_bytes: int = Field(ge=0)


class SchedulerDecisionPayload(EventPayload):
    selected_task_id: UUID | None = None
    reason: str
    score: float | None = None
    deferred: dict[UUID, str] = Field(default_factory=dict)


class AgentHeartbeatPayload(EventPayload):
    agent_id: str = Field(min_length=1)
    status: str
    current_task_id: UUID | None = None
    heartbeat_id: UUID | None = None


class AgentRegisteredPayload(EventPayload):
    agent_id: str = Field(min_length=1)
    enabled: bool
    model_preference: str | None = None


class AgentEnabledPayload(EventPayload):
    agent_id: str = Field(min_length=1)


class AgentStatusChangedPayload(EventPayload):
    agent_id: str = Field(min_length=1)
    from_status: str | None = None
    to_status: str
    heartbeat_id: UUID | None = None
    current_task_id: UUID | None = None


class ErrorRaisedPayload(EventPayload):
    error_type: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorRecordedPayload(EventPayload):
    error_type: str
    message: str
    aggregate_type: str | None = None
    aggregate_id: UUID | None = None


class ErrorRecoveryAttemptedPayload(EventPayload):
    recovery_attempt_id: UUID
    action: str
    outcome: str
    resolved: bool


class ErrorResolvedPayload(EventPayload):
    note: str | None = None


class RecoveryAttemptedPayload(EventPayload):
    operation: str
    attempt: int = Field(ge=0)
    success: bool
    reason: str
    max_attempts: int | None = Field(default=None, ge=0)
    previous_owner: str | None = None


class DecisionRecordedPayload(EventPayload):
    decision: str
    rationale: str
    evidence: list[str] = Field(default_factory=list)


class CopilotSessionStartedPayload(EventPayload):
    model: str
    prompt_summary: str


class CopilotSessionFinishedPayload(EventPayload):
    outcome: str
    duration_seconds: float = Field(ge=0)


class CopilotReportReceivedPayload(EventPayload):
    report: dict[str, Any]
    ready_for_integration: bool


class GitBranchCreatedPayload(EventPayload):
    branch: str
    base_branch: str


class GitCommitCreatedPayload(EventPayload):
    commit_hash: str = Field(min_length=1)
    message: str
    files: list[str] = Field(default_factory=list)


class GitPrOpenedPayload(EventPayload):
    number: int = Field(ge=1)
    url: str
    head_branch: str
    base_branch: str


class GitMergeCompletedPayload(EventPayload):
    source_branch: str
    target_branch: str
    commit_hash: str = Field(min_length=1)


class SkippedModelPayload(EventPayload):
    """A model the router passed over before the one that served the request."""

    provider: str
    model: str
    rank: int | None = Field(default=None, ge=1)
    reason: str = Field(max_length=300)


class ProviderRequestCompletedPayload(EventPayload):
    provider: str
    model: str
    tokens: int = Field(ge=0)
    cost: float = Field(ge=0)
    latency_ms: float = Field(ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    status: str = "succeeded"
    attempt: int = Field(default=1, ge=1)
    error_type: str | None = None
    # Redacted status and provider message of a failed call, for diagnosing 4xx/5xx from the DB.
    error_detail: str | None = Field(default=None, max_length=300)
    usage_estimated: bool = False
    cost_estimate_unknown: bool = False
    # Routing by the agent's model assignment: the rank used (``None`` for the final fallback)
    # and why each higher-ranked or earlier model was skipped.
    assignment: Literal["assigned", "fallback"] | None = None
    assignment_rank: int | None = Field(default=None, ge=1)
    skipped: list[SkippedModelPayload] = Field(default_factory=list)


class ProviderUsageRecordedPayload(EventPayload):
    provider: str
    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_usd: Decimal = Field(ge=0)
    status: str


class CapabilityDiscoveredPayload(EventPayload):
    name: str
    provider: str | None = None
    version: str | None = None


class CapabilityEvidenceAddedPayload(EventPayload):
    approach_name: str
    finding_id: UUID
    evidence_ids: list[UUID]
    description: str = ""
    dependencies: list[str] = Field(default_factory=list)
    resource_estimates: dict[str, Any] = Field(default_factory=dict)
    known_limitations: list[str] = Field(default_factory=list)
    requirement_id: UUID | None = None


class CapabilityTransitionedPayload(EventPayload):
    from_status: str
    to_status: str
    details: dict[str, Any] = Field(default_factory=dict)


class RequirementCreatedPayload(EventPayload):
    title: str
    requirement_type: str
    source_finding_id: UUID | None = None
    security_review_required: bool = False


class RequirementStatusChangedPayload(EventPayload):
    from_status: str
    to_status: str
    reason: str | None = None


class FindingSubmittedPayload(EventPayload):
    question: str
    classification: str
    confidence: float = Field(ge=0, le=1)
    evidence_count: int = Field(ge=0)


class FindingEvidenceAddedPayload(EventPayload):
    evidence_id: UUID
    source_uri: str | None = None
    trust_level: str | None = None


class FindingStatusChangedPayload(EventPayload):
    from_status: str
    to_status: str
    rationale: str | None = None


class AuthorizationRequestedPayload(EventPayload):
    question: str
    security_decision_id: UUID | None = None
    expires_at: datetime | None = None


class AuthorizationAnsweredPayload(EventPayload):
    response: str | None = None


class AuthorizationExpiredPayload(EventPayload):
    expires_at: datetime | None = None


class PersonCreatedPayload(EventPayload):
    relationship: str | None = None
    access_level: str


class PersonDeletedPayload(EventPayload):
    pass


class PreferenceSetPayload(EventPayload):
    person_id: UUID
    name: str
    previous: Any = None
    value: Any = None
    source: str


class InteractionRecordedPayload(EventPayload):
    person_id: UUID | None = None
    channel: str
    direction: str
    authorization_request_id: UUID | None = None


class KnowledgeEntityPayload(EventPayload):
    entity_type: str
    name: str


class KnowledgeRelationCreatedPayload(EventPayload):
    source_entity_id: UUID
    target_entity_id: UUID
    relation_type: str


class RuntimeStartedPayload(EventPayload):
    agents: list[str] = Field(default_factory=list)
    owner: str
    recovery: dict[str, Any] = Field(default_factory=dict)
    spool_replayed: int | None = Field(default=None, ge=0)
    spool_failed: int | None = Field(default=None, ge=0)


class RuntimeStoppingPayload(EventPayload):
    running_tasks: int = Field(ge=0)


class RuntimeStoppedPayload(EventPayload):
    released_leases: int = Field(ge=0)


EVENT_TYPES: dict[str, type[BaseModel]] = {
    "objective.created": ObjectiveCreatedPayload,
    "objective.updated": ObjectiveUpdatedPayload,
    "objective.priority_changed": ObjectivePriorityChangedPayload,
    "objective.base_priority_changed": ObjectiveBasePriorityChangedPayload,
    "objective.status_changed": ObjectiveStatusChangedPayload,
    "task.created": TaskCreatedPayload,
    "task.priority_changed": TaskPriorityChangedPayload,
    "task.estimates_changed": TaskEstimatesChangedPayload,
    "task.transitioned": TaskTransitionedPayload,
    "task.assigned": TaskAssignedPayload,
    "task.requirement_linked": TaskRequirementLinkedPayload,
    "task.dependency_added": TaskDependencyPayload,
    "task.dependency_removed": TaskDependencyPayload,
    "task.lease_acquired": TaskLeaseAcquiredPayload,
    "task.lease_released": TaskLeaseReleasedPayload,
    "task.lease_expired": TaskLeaseExpiredPayload,
    "task.completed": TaskOutcomePayload,
    "task.blocked": TaskOutcomePayload,
    "task.waiting_for_approval": TaskOutcomePayload,
    "task.waiting_for_verification": TaskOutcomePayload,
    "task.failed": TaskOutcomePayload,
    "task.timed_out": TaskOutcomePayload,
    "task.cancelled": TaskOutcomePayload,
    "task.interrupted": TaskOutcomePayload,
    "task.control_requested": TaskControlRequestedPayload,
    "task.control_resolved": TaskControlResolvedPayload,
    "message.published": MessagePublishedPayload,
    "message.delivered": MessageDeliveredPayload,
    "message.processing": MessageProcessingPayload,
    "message.requeued": MessageRequeuedPayload,
    "message.processed": MessageProcessedPayload,
    "message.failed": MessageFailedPayload,
    "security.decision_recorded": SecurityDecisionPayload,
    "security.operation_blocked": SecurityOperationBlockedPayload,
    "execution.started": ExecutionStartedPayload,
    "execution.finished": ExecutionFinishedPayload,
    "test.run_finished": TestRunFinishedPayload,
    "test.run_created": TestRunCreatedPayload,
    "test.results_added": TestResultsAddedPayload,
    "capability.status_changed": CapabilityStatusChangedPayload,
    "capability.discovered": CapabilityDiscoveredPayload,
    "capability.evidence_added": CapabilityEvidenceAddedPayload,
    "capability.transitioned": CapabilityTransitionedPayload,
    "requirement.created": RequirementCreatedPayload,
    "requirement.status_changed": RequirementStatusChangedPayload,
    "finding.submitted": FindingSubmittedPayload,
    "finding.evidence_added": FindingEvidenceAddedPayload,
    "finding.status_changed": FindingStatusChangedPayload,
    "authorization.requested": AuthorizationRequestedPayload,
    "authorization.approved": AuthorizationAnsweredPayload,
    "authorization.denied": AuthorizationAnsweredPayload,
    "authorization.expired": AuthorizationExpiredPayload,
    "person.created": PersonCreatedPayload,
    "person.deleted": PersonDeletedPayload,
    "preference.set": PreferenceSetPayload,
    "interaction.recorded": InteractionRecordedPayload,
    "kg.entity_created": KnowledgeEntityPayload,
    "kg.entity_updated": KnowledgeEntityPayload,
    "kg.relation_created": KnowledgeRelationCreatedPayload,
    "provider.usage_recorded": ProviderUsageRecordedPayload,
    "runtime.started": RuntimeStartedPayload,
    "runtime.stopping": RuntimeStoppingPayload,
    "runtime.stopped": RuntimeStoppedPayload,
    "resource.measured": ResourceMeasuredPayload,
    "scheduler.decision": SchedulerDecisionPayload,
    "agent.heartbeat": AgentHeartbeatPayload,
    "agent.registered": AgentRegisteredPayload,
    "agent.updated": AgentRegisteredPayload,
    "agent.enabled": AgentEnabledPayload,
    "agent.disabled": AgentEnabledPayload,
    "agent.status_changed": AgentStatusChangedPayload,
    "error.raised": ErrorRaisedPayload,
    "error.recorded": ErrorRecordedPayload,
    "error.recovery_attempted": ErrorRecoveryAttemptedPayload,
    "error.resolved": ErrorResolvedPayload,
    "recovery.attempted": RecoveryAttemptedPayload,
    "decision.recorded": DecisionRecordedPayload,
    "copilot.session_started": CopilotSessionStartedPayload,
    "copilot.session_finished": CopilotSessionFinishedPayload,
    "copilot.report_received": CopilotReportReceivedPayload,
    "git.branch_created": GitBranchCreatedPayload,
    "git.commit_created": GitCommitCreatedPayload,
    "git.pr_opened": GitPrOpenedPayload,
    "git.merge_completed": GitMergeCompletedPayload,
    "provider.request_completed": ProviderRequestCompletedPayload,
}

EVENT_CATEGORIES: dict[str, EventCategory] = {
    name: EventCategory(name.partition(".")[0])
    for name in EVENT_TYPES
    if name.partition(".")[0] in EventCategory
}
EVENT_CATEGORIES.update(
    {
        "execution.started": EventCategory.RUNTIME,
        "execution.finished": EventCategory.RUNTIME,
        "scheduler.decision": EventCategory.DECISION,
        "recovery.attempted": EventCategory.RUNTIME,
        "provider.request_completed": EventCategory.RESOURCE,
        "finding.submitted": EventCategory.RESEARCH,
        "finding.evidence_added": EventCategory.RESEARCH,
        "finding.status_changed": EventCategory.RESEARCH,
        "person.created": EventCategory.PERSONALIZATION,
        "person.deleted": EventCategory.PERSONALIZATION,
        "preference.set": EventCategory.PERSONALIZATION,
        "interaction.recorded": EventCategory.PERSONALIZATION,
        "kg.entity_created": EventCategory.KNOWLEDGE,
        "kg.entity_updated": EventCategory.KNOWLEDGE,
        "kg.relation_created": EventCategory.KNOWLEDGE,
    }
)


class AetherEvent(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: UUID = Field(default_factory=uuid4)
    event_type: str = Field(min_length=1, max_length=64)
    category: EventCategory
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    source: str = Field(min_length=1, max_length=64)
    actor: AgentId | str = Field(min_length=1, max_length=24)
    aggregate_type: str = Field(min_length=1, max_length=32)
    aggregate_id: UUID
    objective_id: UUID | None = None
    task_id: UUID | None = None
    correlation_id: UUID = Field(default_factory=uuid4)
    session_id: UUID | None = None
    branch: str | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=200)
    payload: SerializeAsAny[EventPayload]

    @field_validator("timestamp")
    @classmethod
    def require_utc_timestamp(cls, value: datetime) -> datetime:
        if value.utcoffset() is None:
            raise ValueError("event timestamp must include a timezone")
        return value.astimezone(UTC)

    @field_validator("payload", mode="before")
    @classmethod
    def validate_payload(cls, value: Any, info: ValidationInfo) -> BaseModel:
        event_type = info.data.get("event_type")
        payload_type = EVENT_TYPES.get(event_type)
        if payload_type is None:
            raise ValueError(f"unknown event type: {event_type}")
        return payload_type.model_validate(value)

    @model_validator(mode="after")
    def validate_category(self) -> "AetherEvent":
        if self.category != EVENT_CATEGORIES[self.event_type]:
            raise ValueError(f"incorrect category for event type: {self.event_type}")
        return self


def build_event(event_type: str, **kwargs: Any) -> AetherEvent:
    """Build a registered event, inferring its category unless supplied explicitly."""
    if event_type not in EVENT_TYPES:
        raise ValueError(f"unknown event type: {event_type}")
    kwargs.setdefault("category", EVENT_CATEGORIES[event_type])
    return AetherEvent(event_type=event_type, **kwargs)


# --- security / tools events (T-020) ---


class SecurityOperationBlockedHashedPayload(SecurityOperationBlockedPayload):
    input_hash: str | None = Field(default=None, min_length=64, max_length=64)


class SecurityOperationAuthorizedPayload(EventPayload):
    operation: str
    kind: str
    input_hash: str = Field(min_length=64, max_length=64)
    grant_id: UUID
    expires_at: datetime
    decision_id: UUID | None = None
    user_request_id: UUID | None = None


class SecurityUserAuthorizationRequestedPayload(EventPayload):
    operation: str
    input_hash: str = Field(min_length=64, max_length=64)
    request_id: UUID
    decision_id: UUID
    question: str


EVENT_TYPES.update(
    {
        "security.operation_blocked": SecurityOperationBlockedHashedPayload,
        "security.operation_authorized": SecurityOperationAuthorizedPayload,
        "security.user_authorization_requested": SecurityUserAuthorizationRequestedPayload,
    }
)
EVENT_CATEGORIES.update(
    {
        "security.operation_authorized": EventCategory.SECURITY,
        "security.user_authorization_requested": EventCategory.SECURITY,
    }
)


# --- security wiring (T-022) ---


class RuntimeSecurityInitializedPayload(EventPayload):
    """Non-secret summary of the security services built at startup."""

    policy_fingerprint: str = Field(min_length=64, max_length=64)
    tool_count: int = Field(ge=0)
    tools: list[str] = Field(default_factory=list)
    allowlist_sizes: dict[str, int] = Field(default_factory=dict)


class SecurityUserGrantRecordedPayload(EventPayload):
    """The user granted read-only web research of one host for one objective."""

    host: str = Field(min_length=1, max_length=253)
    kind: Literal["web_fetch"]
    expires_at: datetime
    granted_by: str = Field(min_length=1, max_length=24)


EVENT_TYPES["security.user_grant_recorded"] = SecurityUserGrantRecordedPayload
EVENT_CATEGORIES["security.user_grant_recorded"] = EventCategory.SECURITY

EVENT_TYPES["runtime.security_initialized"] = RuntimeSecurityInitializedPayload
EVENT_CATEGORIES["runtime.security_initialized"] = EventCategory.RUNTIME


# --- model router wiring (T-024) ---


class RuntimeModelsInitializedPayload(EventPayload):
    """Non-secret summary of the model router built at startup: names, availability, counts."""

    mock: bool = False
    providers: list[dict[str, Any]] = Field(default_factory=list)
    model_count: int = Field(ge=0)
    max_concurrent_llm_requests: int = Field(ge=1)


EVENT_TYPES["runtime.models_initialized"] = RuntimeModelsInitializedPayload
EVENT_CATEGORIES["runtime.models_initialized"] = EventCategory.RUNTIME


class CredentialsChangedPayload(EventPayload):
    provider: Literal["azure_openai", "azure_anthropic", "groq", "github"]
    fields_set: list[str]
    action: Literal["updated"]


EVENT_TYPES["settings.credentials_changed"] = CredentialsChangedPayload
EVENT_CATEGORIES["settings.credentials_changed"] = EventCategory.SECURITY
EVENT_TYPES["runtime.models_reloaded"] = RuntimeModelsInitializedPayload
EVENT_CATEGORIES["runtime.models_reloaded"] = EventCategory.RUNTIME


# --- per-objective LLM governance (T-045) ---


class ProviderBudgetExhaustedPayload(EventPayload):
    """An agent's per-objective LLM allowance is spent; it must use deterministic fallbacks."""

    agent: str
    reason: str
    requests: int = Field(ge=0)
    tokens: int = Field(ge=0)
    max_requests: int | None = Field(default=None, ge=0)
    max_tokens: int | None = Field(default=None, ge=0)


class ProviderCircuitOpenedPayload(EventPayload):
    """Too many consecutive LLM failures for one agent and objective; LLM use is stopped."""

    agent: str
    consecutive_failures: int = Field(ge=1)
    threshold: int = Field(ge=1)
    last_error: str | None = None


class ProviderCircuitClosedPayload(EventPayload):
    """A half-open probe call succeeded; LLM use resumes for this agent and objective."""

    agent: str
    probe: bool = True
    consecutive_failures: int = Field(default=0, ge=0)


EVENT_TYPES["provider.budget_exhausted"] = ProviderBudgetExhaustedPayload
EVENT_TYPES["provider.circuit_opened"] = ProviderCircuitOpenedPayload
EVENT_TYPES["provider.circuit_closed"] = ProviderCircuitClosedPayload
EVENT_CATEGORIES["provider.budget_exhausted"] = EventCategory.PROVIDER
EVENT_CATEGORIES["provider.circuit_opened"] = EventCategory.PROVIDER
EVENT_CATEGORIES["provider.circuit_closed"] = EventCategory.PROVIDER


# --- notification dedupe (T-047) ---


class CommunicationSuppressedPayload(EventPayload):
    """MUSE suppressed a notice duplicating one the audience already got within the window."""

    request_message_id: UUID
    duplicate_of_message_id: UUID
    duplicate_of_interaction_id: UUID
    audience: UUID | None = None
    notice_kind: str
    dedupe_hash: str = Field(min_length=64, max_length=64)
    reason: str


EVENT_TYPES["communication.suppressed"] = CommunicationSuppressedPayload
EVENT_CATEGORIES["communication.suppressed"] = EventCategory.DECISION


# --- per-agent work queues (T-053) ---


class TaskAccessDeniedPayload(EventPayload):
    """An agent asked its work queue for a task (or task list) it may not see."""

    requested_by: str = Field(min_length=1, max_length=24)
    operation: str = Field(min_length=1, max_length=64)
    owner: str | None = Field(default=None, max_length=24)
    reason: str = Field(min_length=1, max_length=500)


EVENT_TYPES["task.access_denied"] = TaskAccessDeniedPayload
EVENT_CATEGORIES["task.access_denied"] = EventCategory.TASK


# --- skills and workflows (T-067) ---


class SkillCompletedPayload(EventPayload):
    """An agent ran one skill directly (outside a workflow); content is never stored here."""

    skill: str = Field(min_length=1, max_length=120)
    agent: str = Field(min_length=1, max_length=24)
    status: Literal["succeeded", "failed"]
    duration_ms: float = Field(ge=0)
    error: str | None = Field(default=None, max_length=500)


class WorkflowDefinitionRegisteredPayload(EventPayload):
    name: str = Field(min_length=1, max_length=120)
    version: int = Field(ge=1)
    owner_agent: str = Field(min_length=1, max_length=24)
    status: str = Field(min_length=1, max_length=24)
    built_in: bool
    steps: int = Field(ge=1)
    definition_hash: str = Field(min_length=64, max_length=64)


class WorkflowRunStartedPayload(EventPayload):
    workflow: str = Field(min_length=1, max_length=120)
    version: int = Field(ge=1)
    agent: str = Field(min_length=1, max_length=24)
    steps: int = Field(ge=1)
    dry_run: bool = False
    resumed: bool = False


class WorkflowStepFinishedPayload(EventPayload):
    workflow: str = Field(min_length=1, max_length=120)
    step: str = Field(min_length=1, max_length=64)
    skill: str = Field(min_length=1, max_length=120)
    status: Literal["succeeded", "failed", "skipped"]
    attempts: int = Field(ge=0)
    duration_ms: float = Field(ge=0)
    error: str | None = Field(default=None, max_length=500)


class WorkflowRunFinishedPayload(EventPayload):
    workflow: str = Field(min_length=1, max_length=120)
    version: int = Field(ge=1)
    status: Literal["succeeded", "failed", "cancelled"]
    steps_succeeded: int = Field(ge=0)
    steps_skipped: int = Field(ge=0)
    error: str | None = Field(default=None, max_length=500)


class WorkflowDefinitionStatusChangedPayload(EventPayload):
    name: str = Field(min_length=1, max_length=120)
    version: int = Field(ge=1)
    from_status: str | None = Field(default=None, max_length=24)
    to_status: str = Field(min_length=1, max_length=24)
    actor: str = Field(min_length=1, max_length=24)
    rationale: str = Field(default="", max_length=500)


for _type, _model in (
    ("skill.completed", SkillCompletedPayload),
    ("workflow.definition_status_changed", WorkflowDefinitionStatusChangedPayload),
    ("workflow.definition_registered", WorkflowDefinitionRegisteredPayload),
    ("workflow.run_started", WorkflowRunStartedPayload),
    ("workflow.step_finished", WorkflowStepFinishedPayload),
    ("workflow.run_finished", WorkflowRunFinishedPayload),
):
    EVENT_TYPES[_type] = _model
    EVENT_CATEGORIES[_type] = EventCategory.WORKFLOW
