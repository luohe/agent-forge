# OpenAPI v1 Controller Rules

These rules apply only to `controllers/openapi/**`, which owns the `/openapi/v1` protocol surface.

- Treat `/openapi/v1` as an independent external protocol, not as the default replacement for Console (`/console/api`), Web (`/api`), or Service (`/v1`) APIs.
- Use this surface's `@accepts` and `@returns` contract decorators, canonical `ErrorBody`, validation behavior, pagination models, and version gate consistently with the existing implementation and tests.
- Keep request and response models local to this surface. Reuse application services and domain policy where appropriate, but adapt authentication, DTOs, errors, status codes, and serialization at this controller boundary.
- Do not import historical controller wire DTOs to avoid defining an OpenAPI v1 contract. Likewise, do not make Console, Web, or Service controllers depend on `controllers.openapi` wire types or decorators.
- Validation failures, strict unknown-field behavior, the `PaginationEnvelope` shape and limits, and difyctl compatibility requirements are protocol-specific. Verify the exact endpoint contract instead of projecting these rules onto another surface.
- Any breaking change must update the versioning/compatibility policy, generated OpenAPI artifacts, client impact, and relevant contract tests.
- Before editing this directory, also read `../API_SCHEMA_GUIDE.md`; its shared Pydantic and Swagger practices apply only where they do not conflict with this surface's dedicated contract helpers.
