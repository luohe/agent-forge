"""Safely hand Node-created workspace files to the non-root Runner UID."""

from __future__ import annotations

import os
import stat
import sys
from collections.abc import Iterable
from pathlib import Path

_OPEN_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def container_uid_for_host(configured_uid: int, *, platform: str | None = None) -> int | None:
    """Enable ownership handoff on Linux; Docker Desktop manages macOS bind mounts."""

    if configured_uid != 1001:
        # DockerAppRuntime starts the Runner as fixed numeric UID/GID 1001.
        raise ValueError("AGENT_APP_CONTAINER_UID must match the Runner UID 1001")
    host_platform = sys.platform if platform is None else platform
    return configured_uid if host_platform.startswith("linux") else None


def chown_directory(path: Path, uid: int) -> None:
    """Chown one directory after securely opening every path component."""

    descriptor = _open_directory(path)
    try:
        os.fchown(descriptor, uid, uid)
    finally:
        os.close(descriptor)


def chown_tree(path: Path, uid: int) -> None:
    """Chown a directory tree without following any symbolic link.

    Directory file descriptors keep traversal anchored to the opened directories.
    A symlink is itself chowned with ``follow_symlinks=False`` and is never opened.
    """

    descriptor = _open_directory(path)
    try:
        _chown_directory(descriptor, uid)
    finally:
        os.close(descriptor)


def chown_paths(paths: Iterable[Path], uid: int) -> None:
    """Chown known directories without following final or intermediate links."""

    for path in paths:
        chown_directory(path, uid)


def _open_directory(path: Path) -> int:
    """Open an absolute or relative directory path without following symlinks."""

    if ".." in path.parts:
        raise ValueError("parent traversal is not accepted")
    if path.is_absolute():
        descriptor = os.open(path.anchor, _OPEN_DIRECTORY_FLAGS)
        parts = path.parts[1:]
    else:
        descriptor = os.open(".", _OPEN_DIRECTORY_FLAGS)
        parts = path.parts
    try:
        for name in parts:
            if not name or name == ".":
                continue
            child = os.open(name, _OPEN_DIRECTORY_FLAGS, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _chown_directory(descriptor: int, uid: int) -> None:
    os.fchown(descriptor, uid, uid)
    for name in os.listdir(descriptor):
        try:
            mode = os.stat(name, dir_fd=descriptor, follow_symlinks=False).st_mode
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(mode):
            try:
                os.chown(name, uid, uid, dir_fd=descriptor, follow_symlinks=False)
            except FileNotFoundError:
                pass
            continue
        try:
            child = os.open(name, _OPEN_DIRECTORY_FLAGS, dir_fd=descriptor)
        except FileNotFoundError:
            continue
        try:
            _chown_directory(child, uid)
        finally:
            os.close(child)
