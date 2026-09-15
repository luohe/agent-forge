"""SDK-current-chain attachment content contracts and safe response metadata."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote


class AttachmentContentNotFoundError(Exception):
    pass


class AttachmentContentUnsupportedError(Exception):
    pass


class AttachmentContentInvalidError(Exception):
    pass


class AttachmentContentTooLargeError(Exception):
    pass


@dataclass(frozen=True)
class AttachmentContent:
    content: bytes
    media_type: str
    name: str
    previewable: bool

    def headers(self, *, download: bool) -> dict[str, str]:
        disposition = "inline" if self.previewable and not download else "attachment"
        ascii_name = "".join(
            character if 32 <= ord(character) < 127 and character not in {'"', "\\"} else "_" for character in self.name
        )
        encoded_name = quote(self.name, safe="")
        return {
            "Content-Disposition": f"{disposition}; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded_name}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-cache",
        }
