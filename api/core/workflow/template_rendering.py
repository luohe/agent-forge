from __future__ import annotations

from collections.abc import Mapping
from typing import Any, override

from jinja2 import BaseLoader, Environment, TemplateSyntaxError, UndefinedError

from graphon.template_rendering import Jinja2TemplateRenderer, TemplateRenderError


class LocalJinja2TemplateRenderer(Jinja2TemplateRenderer):
    """Local Jinja2 renderer — no sandbox HTTP call required."""

    def __init__(self) -> None:
        self._env = Environment(loader=BaseLoader(), autoescape=False)

    @override
    def render_template(self, template: str, variables: Mapping[str, Any]) -> str:
        try:
            tmpl = self._env.from_string(template)
            return tmpl.render(**variables)
        except (TemplateSyntaxError, UndefinedError) as exc:
            raise TemplateRenderError(str(exc)) from exc


# Keep the old name as an alias so existing imports still resolve.
CodeExecutorJinja2TemplateRenderer = LocalJinja2TemplateRenderer
