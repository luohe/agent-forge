import pytest

from core.memory.token_buffer_memory import TokenBufferMemory


def test_token_buffer_memory_is_fail_fast_stub():
    with pytest.raises(NotImplementedError, match="Legacy token-buffer memory has been removed"):
        TokenBufferMemory()
