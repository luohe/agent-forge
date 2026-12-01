from __future__ import annotations

import shlex
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[6]
AGENT_NODE_DOCKERFILE = REPOSITORY_ROOT / "docker/agent-node/Dockerfile"
AGENT_NODE_SUPERVISOR = REPOSITORY_ROOT / "docker/agent-node/dind-supervisord.conf"
AGENT_FORGE_DOCKERFILE = REPOSITORY_ROOT / "docker/agent-forge/Dockerfile"
AGENT_FORGE_START_SQUID = REPOSITORY_ROOT / "docker/agent-forge/start-squid.sh"
SSRF_PROXY_ENTRYPOINT = REPOSITORY_ROOT / "docker/ssrf_proxy/docker-entrypoint.sh"
DOCKERIGNORE = REPOSITORY_ROOT / ".dockerignore"
SQUID_COMMON_CONFIG = REPOSITORY_ROOT / "docker/ssrf_proxy/squid-common.conf.template"
SQUID_CONFIG = REPOSITORY_ROOT / "docker/ssrf_proxy/squid.conf.template"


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


def test_agent_forge_embedded_squid_allows_git_ssh_connect_through_both_port_guards() -> None:
    common_lines = set(SQUID_COMMON_CONFIG.read_text(encoding="utf-8").splitlines())
    proxy_lines = set(SQUID_CONFIG.read_text(encoding="utf-8").splitlines())
    dockerfile = AGENT_FORGE_DOCKERFILE.read_text(encoding="utf-8")
    start_squid = AGENT_FORGE_START_SQUID.read_text(encoding="utf-8")

    # This shared template is loaded by the AgentForge image's embedded Squid.
    assert "COPY docker/ssrf_proxy/squid.conf.template" in dockerfile
    assert "COPY docker/ssrf_proxy/squid-common.conf.template" in dockerfile
    assert "expand_env /etc/squid/squid.conf.template > /etc/squid/squid.conf" in start_squid
    assert "expand_env /etc/squid/dify_common.conf.template > /etc/squid/dify_common.conf" in start_squid

    # Agent Node's CONNECT is subject to Safe_ports as well as SSL_ports.
    assert "acl Safe_ports port 22\t\t# ssh" in common_lines
    assert "acl SSL_ports port 22" in common_lines
    assert "http_access deny !Safe_ports" in proxy_lines
    assert "http_access deny CONNECT !SSL_ports" in proxy_lines


def test_agent_forge_embedded_squid_writes_logs_under_export() -> None:
    common = SQUID_COMMON_CONFIG.read_text(encoding="utf-8")
    start_squid = AGENT_FORGE_START_SQUID.read_text(encoding="utf-8")
    standalone_entrypoint = SSRF_PROXY_ENTRYPOINT.read_text(encoding="utf-8")

    assert "export SQUID_LOG_DIR=${SQUID_LOG_DIR:-/export/logs/squid}" in start_squid
    assert 'mkdir -p "$SQUID_LOG_DIR"' in start_squid
    assert "access_log daemon:${SQUID_LOG_DIR}/access.log dify_log" in common
    assert "cache_log ${SQUID_LOG_DIR}/cache.log" in common
    assert "/var/log/squid" not in common

    # The standalone SSRF image retains its existing log directory.
    assert "export SQUID_LOG_DIR=${SQUID_LOG_DIR:-/var/log/squid}" in standalone_entrypoint
    assert 'tail -F "$SQUID_LOG_DIR/access.log"' in standalone_entrypoint

    # Both entrypoints run as root, while Squid and its log daemon use proxy.
    # Create only the two configured files explicitly: recursive chown on an
    # operator-provided directory would be unsafe (for example, SQUID_LOG_DIR=/).
    touch = 'touch "$SQUID_LOG_DIR/access.log" "$SQUID_LOG_DIR/cache.log"'
    chown = 'chown proxy:proxy "$SQUID_LOG_DIR" "$SQUID_LOG_DIR/access.log" "$SQUID_LOG_DIR/cache.log"'
    for script in (start_squid, standalone_entrypoint):
        mkdir_index = script.index('mkdir -p "$SQUID_LOG_DIR"')
        touch_index = script.index(touch)
        chown_index = script.index(chown)
        assert mkdir_index < touch_index < chown_index
        assert 'chown -R proxy:proxy "$SQUID_LOG_DIR"' not in script


def test_agent_node_sshd_writes_terminal_log_under_export() -> None:
    supervisor = AGENT_NODE_SUPERVISOR.read_text(encoding="utf-8")

    assert "command=/app/bin/logwrap.sh /export/logs/sshd.log /usr/sbin/sshd -D -e" in supervisor
    assert "/var/log/agentforge/sshd.log" not in supervisor
