# API Schema Guide

This guide describes the expected Flask-RESTX + Pydantic pattern for controller request payloads, query
parameters, response schemas, and Swagger documentation.

## Scope And API Surfaces

This guide covers shared Flask-RESTX + Pydantic implementation practices and the compatibility rules for Dify's established API surfaces:

| Surface | Controller directory | URL prefix | Primary identity |
|---|---|---|---|
| Console API | `controllers/console/**` | `/console/api` | Account plus current tenant/workspace |
| Web API | `controllers/web/**` | `/api` | Published app passport/JWT plus end user |
| Service API | `controllers/service_api/**` | `/v1` | App or dataset API key; endpoint-specific external user |
| OpenAPI v1 | `controllers/openapi/**` | `/openapi/v1` | Its dedicated external-client contract |

The first three rows are the established Dify API surfaces discussed below. `/openapi/v1` is an independent protocol with scoped rules in `controllers/openapi/AGENTS.md`. Its `@accepts`/`@returns`, canonical `ErrorBody`, validation status, pagination envelope and limits, strict unknown-field behavior, and client-version gate are **OpenAPI v1 only**. Do not apply them to Console, Web, or Service endpoints unless that endpoint's existing contract explicitly does so.

Shared business services and domain policy may serve more than one surface. Their HTTP adapters must still preserve each surface's authentication subject, request and response DTOs, status codes, error body, pagination, and streaming behavior.

## Principles

- Use Pydantic `BaseModel` for request bodies and query parameters.
- Use `fields.base.ResponseModel` for response DTOs.
- Keep runtime validation and Swagger documentation wired to the same Pydantic model.
- Prefer explicit validation and serialization in controller methods over Flask-RESTX marshalling.
- Do not add new Flask-RESTX `fields.*` dictionaries, `Namespace.model(...)` exports, or `@marshal_with(...)` for migrated or new endpoints.
- Do not use `@ns.expect(...)` for GET query parameters. Flask-RESTX documents that as a request body.

## Public System Features Contract

The Console and Web `/system-features` endpoints share `SystemFeatureModel`. They are unauthenticated and may be
requested during root SSR, so treat this response as a minimal public bootstrap allowlist. It is not a general
configuration endpoint, a feature registry, or a mirror of environment and Enterprise settings. Existing fields are
legacy inventory and do not establish precedent for new fields.

A new field is eligible only when all of the following are true:

1. Both Console and Web have named production consumers for the field.
2. Both consumers need the value before authentication and tenant/workspace bootstrap to render initial state or
   choose an authentication flow.
3. The value varies at runtime or by deployment and cannot be safely derived from an existing public contract.
4. The value is non-sensitive, safe to disclose without authentication, and has stable public API semantics.
5. Sending the value on every root bootstrap is demonstrably clearer and cheaper than a consumer-owned query.

Do not add:

- Backend-only policy or enforcement inputs, including security decisions, upload limits, or integration toggles.
- Console-only or Web-only configuration.
- Tenant, workspace, account, permission, billing-detail, or other post-authentication state.
- Provider payloads, operational diagnostics, large nested objects, or values without active consumers.
- Speculative fields added for possible future use.

Route excluded values to their actual owner:

- Keep backend enforcement behind a narrow service method or domain policy.
- Serve post-authentication state from an authenticated domain endpoint.
- Serve surface-specific bootstrap state from a Console- or Web-specific endpoint and account for its SSR, caching,
  and failure cost explicitly.
- Load large, slow, or page-specific data lazily through a consumer-owned query.

Every pull request that adds a System Features field must:

- Name both production consumer paths and explain why they require the value before authentication.
- Document the root SSR request, payload, caching, and failure-mode impact.
- Update the Pydantic owner, regenerate OpenAPI Markdown and TypeScript/Zod contracts, and update shared fixtures.
- Add Console and Web schema regression coverage. Do not hand-edit generated contracts or add compatibility defaults.

Reviewers should reject a field when its owner, pre-authentication need, or consumers are unclear.

## Established Dify Wire Protocol

The following rules apply to new or changed Console, Web, and Service endpoints. For an existing endpoint, its controller, DTOs, tests, generated schema, and consumers remain the final source of truth when historical behavior differs.

### Compatibility Priority

- Preserve an existing endpoint's path, HTTP method, request fields, defaults, omission semantics, unknown-field behavior, response fields, nullability, status codes, error codes, pagination shape, and SSE events.
- Migrating an endpoint to Pydantic or generated contracts must not change its wire behavior unless the change is explicitly designed and migrated.
- Do not introduce a breaking change to an existing endpoint merely to make different surfaces look uniform. Use a versioned endpoint or an approved ADR and migration plan.
- Translate expected domain and infrastructure failures at the controller boundary. A known 4xx condition must not fall through as an internal 500.

### Request And Field Conventions

- JSON wire fields normally use `snake_case`; there is no global camelCase conversion. Preserve explicit aliases and endpoint-specific exceptions.
- Treat absent, `null`, empty, and defaulted values as distinct whenever the existing contract does.
- Validate request bodies and query parameters from a documented Pydantic model for new and migrated endpoints. Runtime validation and OpenAPI documentation must use the same model.
- Keep multipart boundaries browser/client generated. Document file count, filename, size, media-type, and body-part rules explicitly.
- Time representation is endpoint-specific. Existing APIs commonly use Unix epoch seconds, but do not convert an established ISO/datetime contract without a migration.

### Success Responses And Status Codes

There is no global success envelope for Console, Web, or Service APIs:

- A single resource normally returns its DTO directly.
- List and pagination endpoints use their documented wrapper, often with `data`; do not add or remove a wrapper for consistency alone.
- Simple actions may use an established `{ "result": "success" }` response.
- Resource creation and upload normally use `201 Created` when the endpoint creates a resource.
- `204 No Content` must not contain a serialized body.
- Binary responses return bytes with the documented media type and headers; they are not wrapped in JSON.

Use status codes for their established semantics. Do not collapse authentication, authorization, conflicts, size limits, unsupported media types, semantic validation, rate limits, or upstream failures into a generic 400 or 500. Common meanings include:

- `400`: malformed request or endpoint-specific precondition
- `401`: missing or invalid authentication
- `403`: authenticated caller lacks access or the API capability is disabled
- `404`: resource is unavailable under the caller's ownership scope
- `409`: conflict, version mismatch, or concurrent state rejection
- `413`: request, file, or attachment is too large
- `415`: unsupported media type
- `422`: semantically invalid or unsupported content where the endpoint uses this distinction
- `429`: rate or quota limit
- `500`: unexpected server failure only
- `502`/`503`: upstream/runtime failure or temporary unavailability where defined

### Error Responses

The primary Console, Web, and Service error shape is:

```json
{
  "code": "machine_readable_snake_case_code",
  "message": "Human-readable message",
  "status": 400
}
```

- Reuse an existing domain-specific `BaseHTTPException` or define a surface-owned equivalent with a stable `error_code`.
- Keep `code`, `message`, and HTTP/body `status` semantically aligned. Do not reuse an unrelated error merely because its HTTP status matches.
- Field errors may include established additional fields such as `params`; preserve endpoint-specific compatibility.
- Some legacy authentication responses omit body `status`. Clients may tolerate that exception, but new code must not use it as precedent for unrelated errors.
- Do not use the `/openapi/v1` canonical `ErrorBody`, `hint`, or `details` contract as the default for these surfaces.
- Frontend and SDK consumers must retain the structured error instead of reducing it to an HTTP-status-only message.

### Pagination

Dify has more than one established pagination contract. Use the one owned by the endpoint:

- Page pagination commonly accepts `page` and `limit` and returns `page`, `limit`, `total`, `has_more`, and `data`.
- Cursor/infinite-scroll pagination commonly accepts `last_id` and `limit` and returns `limit`, `has_more`, and `data`.
- Limits and maximums are endpoint contracts, not a single global constant.

Do not add `total`, rename `last_id`, or switch pagination strategy without treating it as a compatibility change.

### Authentication And Ownership

- **Console:** derive the account and current tenant/workspace from the authenticated management context. Apply the established setup, initialization, role, and owner-chain checks.
- **Web:** derive the published App, tenant, passport/JWT identity, and EndUser from the Web authentication boundary. Do not accept trusted tenant or App ownership from request payloads.
- **Service:** authenticate with the App or dataset Bearer API key. Derive App/Tenant scope from that key; handle endpoint-specific external `user` according to the existing contract.
- Do not share authentication decorators across surfaces merely to reduce code. Resource hiding and 401/403/404 behavior are part of each surface's contract.

### Streaming, Uploads, And Downloads

- SSE responses use `text/event-stream` and preserve the endpoint's event names, JSON fields, heartbeat, terminal events, and reconnect semantics.
- Established Dify streams commonly emit `data: <single-line JSON>\n\n`, with the event discriminator inside JSON. Do not change framing or event names without updating all consumers.
- Before response headers are sent, failures use the endpoint's HTTP error protocol. After an SSE connection is established, failures must be represented by the documented stream event; an HTTP status can no longer reliably replace the response.
- New SSE endpoints should explicitly prevent caching and proxy buffering when required by their deployment path.
- Upload endpoints must define whether exactly one file is accepted and must reject missing, unnamed, excessive, oversized, or unsupported files with stable errors rather than silently ignoring input.
- Download and inline-content endpoints must document media type, `Content-Disposition`, cache behavior, and active-content protections.

### Compatibility Checklist

Before merging a new or changed API, answer all of the following in its contract or review record:

1. Which surface owns it, and what are the full prefix, path, and method?
2. Who is the authentication subject, and how are tenant/App/user ownership derived?
3. Are request fields, defaults, omission/null behavior, unknown fields, and limits documented and tested?
4. Are success body, media type, status code, and serialization explicit?
5. Are expected failures mapped to stable error codes and correct HTTP or stream status rather than 500?
6. Does the endpoint preserve its page/cursor pagination, SSE, multipart, upload, or download behavior?
7. Are Pydantic runtime models, Swagger/OpenAPI, and generated clients describing the same contract?
8. Which frontend, SDK, API-key, or external consumers require regression coverage?
9. If anything is breaking, where are the versioned endpoint or approved ADR and migration plan?

## Naming

- Request body models: use a `Payload` suffix.
  - Example: `WorkflowRunPayload`, `DatasourceVariablesPayload`.
- Query parameter models: use a `Query` suffix.
  - Example: `WorkflowRunListQuery`, `MessageListQuery`.
- Response models: use a `Response` suffix and inherit from `ResponseModel`.
  - Example: `WorkflowRunDetailResponse`, `WorkflowRunNodeExecutionListResponse`.
- Use `ListResponse` or `PaginationResponse` for wrapper responses.
  - Example: `WorkflowRunNodeExecutionListResponse`, `WorkflowRunPaginationResponse`.
- Keep these models near the controller when they are endpoint-specific. Move them to `fields/*_fields.py` only when shared by multiple controllers.

## Registering Models For Swagger

Use helpers from `controllers.common.schema`.

```python
from controllers.common.schema import (
    query_params_from_model,
    register_response_schema_models,
    register_schema_models,
)
from libs.helper import dump_response
```

Register request payload and query models with `register_schema_models(...)`:

```python
register_schema_models(
    console_ns,
    WorkflowRunPayload,
    WorkflowRunListQuery,
)
```

Register response models with `register_response_schema_models(...)`:

```python
register_response_schema_models(
    console_ns,
    WorkflowRunDetailResponse,
    WorkflowRunPaginationResponse,
)
```

Response models are registered in Pydantic serialization mode. This matters when a response model uses
`validation_alias` to read internal object attributes but emits public API field names. For example, a response model
can validate from `inputs_dict` while documenting and serializing `inputs`.

## Request Bodies

For non-GET request bodies:

1. Define a Pydantic `Payload` model.
2. Register it with `register_schema_models(...)`.
3. Use `@ns.expect(ns.models[Payload.__name__])` for Swagger documentation.
4. Validate from `ns.payload or {}` inside the controller.

```python
class DraftWorkflowNodeRunPayload(BaseModel):
    inputs: dict[str, Any]
    query: str = ""


register_schema_models(console_ns, DraftWorkflowNodeRunPayload)


@console_ns.expect(console_ns.models[DraftWorkflowNodeRunPayload.__name__])
def post(self, app_model: App, node_id: str):
    payload = DraftWorkflowNodeRunPayload.model_validate(console_ns.payload or {})
    result = service.run(..., inputs=payload.inputs, query=payload.query)
    return dump_response(WorkflowRunNodeExecutionResponse, result)
```

## Query Parameters

For GET query parameters:

1. Define a Pydantic `Query` model.
2. Register it with `register_schema_models(...)` if it is referenced elsewhere in docs, or only use
   `query_params_from_model(...)` if a body schema is not needed.
3. Use `@ns.doc(params=query_params_from_model(QueryModel))`.
4. Validate from `request.args.to_dict(flat=True)` or an explicit dict when type coercion is needed.

```python
class WorkflowRunListQuery(BaseModel):
    last_id: str | None = Field(default=None, description="Last run ID for pagination")
    limit: int = Field(default=20, ge=1, le=100, description="Number of items per page (1-100)")


@console_ns.doc(params=query_params_from_model(WorkflowRunListQuery))
def get(self, app_model: App):
    query = WorkflowRunListQuery.model_validate(request.args.to_dict(flat=True))
    result = service.list(..., limit=query.limit, last_id=query.last_id)
    return dump_response(WorkflowRunPaginationResponse, result)
```

Do not do this for GET query parameters:

```python
@console_ns.expect(console_ns.models[WorkflowRunListQuery.__name__])
def get(...):
    ...
```

That documents a GET request body and is not the expected contract.

## Responses

`204 No Content` responses must not serialize a response body. Return the status using the established controller pattern;
do not return a dictionary, response model, or other payload.

Response models should inherit from `ResponseModel`:

```python
class WorkflowRunNodeExecutionResponse(ResponseModel):
    id: str
    inputs: Any = Field(default=None, validation_alias="inputs_dict")
    process_data: Any = Field(default=None, validation_alias="process_data_dict")
    outputs: Any = Field(default=None, validation_alias="outputs_dict")
```

Document response models with `@ns.response(...)`:

```python
@console_ns.response(
    200,
    "Node run started successfully",
    console_ns.models[WorkflowRunNodeExecutionResponse.__name__],
)
def post(...):
    ...
```

Serialize explicitly:

```python
return dump_response(WorkflowRunNodeExecutionResponse, workflow_node_execution)
```

`dump_response(...)` is the preferred response serialization helper for a single Pydantic response DTO. It validates
with `from_attributes=True` and returns `model_dump(mode="json")`, so SQLAlchemy models, plain objects, dictionaries,
Pydantic aliases, computed fields, and `datetime` values are serialized consistently.

For wrapper responses, pass a dictionary with the public wrapper fields:

```python
return dump_response(
    WorkflowRunPaginationResponse,
    {
        "data": workflow_runs,
        "page": page,
        "limit": limit,
        "has_more": has_more,
    },
)
```

If the service can return `None`, translate that into the expected HTTP error before validation:

```python
workflow_run = service.get_workflow_run(...)
if workflow_run is None:
    raise NotFound("Workflow run not found")

return dump_response(WorkflowRunDetailResponse, workflow_run)
```

Use manual `model_validate(...).model_dump(...)` only when the endpoint needs behavior that `dump_response(...)` does
not provide, such as returning a non-dict payload, intentionally excluding fields, or composing a `(body, status)` tuple.

## Legacy Flask-RESTX Patterns

Avoid adding these patterns to new or migrated endpoints:

- `ns.model(...)` for new request/response DTOs.
- Module-level exported RESTX model objects such as `workflow_run_detail_model`.
- `fields.Nested({...})` with raw inline dict field maps.
- `@marshal_with(...)` for response serialization.
- `@ns.expect(...)` for GET query params.

Existing legacy field dictionaries may remain where an endpoint has not yet been migrated. Keep that compatibility local
to the legacy area and avoid importing RESTX model objects from controllers.

## Verifying Swagger

For schema and documentation changes, run focused tests and generate Swagger JSON:

```bash
uv run --project . pytest tests/unit_tests/controllers/common/test_schema.py
uv run --project . pytest tests/unit_tests/commands/test_generate_swagger_specs.py tests/unit_tests/controllers/test_swagger.py
uv run --project . dev/generate_swagger_specs.py --output-dir /tmp/dify-openapi-check
```

Inspect affected endpoints with `jq`. Check that:

- GET parameters are `in: query`.
- Request bodies appear only where the endpoint has a body.
- Responses reference the expected `*Response` schema.
- Response schemas use public serialized names, not internal validation aliases like `inputs_dict`.
