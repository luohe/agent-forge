from __future__ import annotations

import shlex
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[6]
AGENT_NODE_DOCKERFILE = REPOSITORY_ROOT / "docker/agent-node/Dockerfile"
DOCKERIGNORE = REPOSITORY_ROOT / ".dockerignore"


def _docker_logical_instructions(text: str) -> list[str]:
    instructions: list[str] = []
    pending: list[str] = []
    for raw_line in text.splitlines():
        if raw_line.lstrip().startswith("#"):
            continue
        line = raw_line.strip()
        continued = line.endswith("\\")
        part = line[:-1].rstrip() if continued else line
        if part:
            pending.append(part)
        if not continued:
            if pending:
                instructions.append(" ".join(pending))
                pending = []
    if pending:
        raise ValueError("unterminated Dockerfile continuation")
    return instructions


def _and_commands(run_instruction: str) -> list[list[str]]:
    lexer = shlex.shlex(run_instruction.removeprefix("RUN "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    commands: list[list[str]] = []
    current: list[str] = []
    for token in lexer:
        if token == "&&":
            if current:
                commands.append(current)
                current = []
        else:
            current.append(token)
    if current:
        commands.append(current)
    return commands


def _has_explicit_ssh_client_and_sendenv_reset(dockerfile: str) -> bool:
    instructions = _docker_logical_instructions(dockerfile)
    production_start = next(
        (
            index
            for index, instruction in enumerate(instructions)
            if instruction.startswith("FROM ") and instruction.endswith(" AS production")
        ),
        None,
    )
    if production_start is None:
        return False
    client_installed = False
    sendenv_reset = False
    for instruction in instructions[production_start + 1 :]:
        if not instruction.startswith("RUN "):
            continue
        for command in _and_commands(instruction):
            if command[:2] == ["apt-get", "install"] and "openssh-client" in command[2:]:
                client_installed = True
            if not command or command[0] != "sed" or "-i" not in command or command[-1] != "/etc/ssh/ssh_config":
                continue
            for expression in command[1:-1]:
                if not expression.startswith("s/"):
                    continue
                parts = expression.split("/", 3)
                if (
                    len(parts) == 4
                    and parts[1] == "^[[:space:]]*SendEnv[[:space:]].*"
                    and parts[2].strip() == "SendEnv -*"
                    and parts[3] == ""
                ):
                    sendenv_reset = True
    return client_installed and sendenv_reset


def test_agent_node_explicitly_installs_openssh_client_and_clears_system_sendenv() -> None:
    dockerfile = AGENT_NODE_DOCKERFILE.read_text(encoding="utf-8")
    assert _has_explicit_ssh_client_and_sendenv_reset(dockerfile)

    active_sed = next(line for line in dockerfile.splitlines() if "sed -i -E" in line and "SendEnv" in line)
    negative_cases = {
        "commented package": dockerfile.replace("      openssh-client \\", "      # openssh-client \\", 1),
        "commented sed": dockerfile.replace(active_sed, f"#{active_sed}", 1),
        "wrong replacement": dockerfile.replace("SendEnv -*/", "SendEnv LANG LC_*/", 1),
    }
    for label, mutated in negative_cases.items():
        assert mutated != dockerfile
        assert not _has_explicit_ssh_client_and_sendenv_reset(mutated), label


def test_docker_context_excludes_local_environments_secrets_and_storage() -> None:
    ignored = {
        line.strip()
        for line in DOCKERIGNORE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }

    assert "**/.venv" in ignored
    assert "**/.env" in ignored
    assert "api/storage" in ignored
    assert "**/.env.*" not in ignored
