from collections.abc import Mapping

from jinja2 import BaseLoader, Environment


class Jinja2Formatter:
    _env = Environment(loader=BaseLoader(), autoescape=False)

    @classmethod
    def format(cls, template: str, inputs: Mapping[str, str]) -> str:
        """
        Format template using local Jinja2 (no sandbox required).
        :param template: template
        :param inputs: inputs
        :return:
        """
        tmpl = cls._env.from_string(template)
        return tmpl.render(**inputs)
