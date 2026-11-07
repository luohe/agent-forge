"""
Comprehensive unit tests for AudioService.

This test suite provides complete coverage of audio processing operations in Dify,
following TDD principles with the Arrange-Act-Assert pattern.

## Test Coverage

### 1. Speech-to-Text (ASR) Operations (TestAudioServiceASR)
Tests audio transcription functionality:
- Successful transcription for different app modes
- File validation (size, type, presence)
- Feature flag validation (speech-to-text enabled)
- Error handling for various failure scenarios
- Model instance availability checks

## Testing Approach

- **Isolation Strategy**: External dependencies (ModelManager and FileStorage) are mocked,
  while database paths use isolated in-memory SQLite sessions
- **Factory Pattern**: AudioServiceTestDataFactory provides consistent test data
- **Fixtures**: Mock objects are configured per test method
- **Assertions**: Each test verifies return values, side effects, and error conditions

## Key Concepts

**Audio Formats:**
- Supported: mp3, wav, m4a, flac, ogg, opus, webm
- File size limit: 30 MB

**App Modes:**
- CHAT/COMPLETION/AGENT: Use app_model_config

**Feature Flags:**
- speech_to_text: Enables ASR functionality
"""

from typing import Any
from unittest.mock import MagicMock, Mock, create_autospec, patch

import pytest
from sqlalchemy.orm import Session
from werkzeug.datastructures import FileStorage

from models.agent_config_entities import AgentSoulConfig
from models.model import App, AppMode, AppModelConfig
from services.audio_service import AudioService
from services.errors.audio import (
    AudioTooLargeServiceError,
    NoAudioUploadedServiceError,
    ProviderNotSupportSpeechToTextServiceError,
    SpeechToTextDisabledServiceError,
    UnsupportedAudioTypeServiceError,
)

APP_ID = "11111111-1111-1111-1111-111111111111"
TENANT_ID = "22222222-2222-2222-2222-222222222222"


class AudioServiceTestDataFactory:
    """
    Factory for creating test data and mock objects.

    Provides reusable methods to create consistent mock objects for testing
    audio-related operations.
    """

    @staticmethod
    def create_app_mock(
        app_id: str = "app-123",
        mode: AppMode = AppMode.CHAT,
        tenant_id: str = "tenant-123",
        **kwargs,
    ) -> Mock:
        """
        Create a mock App object.

        Args:
            app_id: Unique identifier for the app
            mode: App mode (CHAT, AGENT, etc.)
            tenant_id: Tenant identifier
            **kwargs: Additional attributes to set on the mock

        Returns:
            Mock App object with specified attributes
        """
        app = create_autospec(App, instance=True)
        app.id = app_id
        app.mode = mode
        app.tenant_id = tenant_id
        app.app_model_config = kwargs.get("app_model_config")
        app.app_model_config_with_session.return_value = app.app_model_config
        for key, value in kwargs.items():
            setattr(app, key, value)
        return app

    @staticmethod
    def create_app_model_config_mock(
        speech_to_text_dict: dict[str, Any] | None = None,
        **kwargs,
    ) -> Mock:
        """
        Create a mock AppModelConfig object.

        Args:
            speech_to_text_dict: Speech-to-text configuration
            **kwargs: Additional attributes to set on the mock

        Returns:
            Mock AppModelConfig object with specified attributes
        """
        config = create_autospec(AppModelConfig, instance=True)
        config.speech_to_text_dict = speech_to_text_dict or {"enabled": False}
        for key, value in kwargs.items():
            setattr(config, key, value)
        return config

    @staticmethod
    def create_file_storage_mock(
        filename: str = "test.mp3",
        mimetype: str = "audio/mp3",
        content: bytes = b"fake audio content",
        **kwargs,
    ) -> Mock:
        """
        Create a mock FileStorage object.

        Args:
            filename: Name of the file
            mimetype: MIME type of the file
            content: File content as bytes
            **kwargs: Additional attributes to set on the mock

        Returns:
            Mock FileStorage object with specified attributes
        """
        file = Mock(spec=FileStorage)
        file.filename = filename
        file.mimetype = mimetype
        file.stream = Mock()
        file.stream.read = Mock(return_value=content)
        for key, value in kwargs.items():
            setattr(file, key, value)
        return file


@pytest.fixture
def factory():
    """Provide the test data factory to all tests."""
    return AudioServiceTestDataFactory


class TestAudioServiceASR:
    """Test speech-to-text (ASR) operations."""

    @patch("services.audio_service.ModelManager.for_tenant", autospec=True)
    def test_transcript_asr_success_chat_mode(self, mock_model_manager_class, factory: AudioServiceTestDataFactory):
        """Test successful ASR transcription in CHAT mode."""
        # Arrange
        app_model_config = factory.create_app_model_config_mock(speech_to_text_dict={"enabled": True})
        app = factory.create_app_mock(
            mode=AppMode.CHAT,
            app_model_config=app_model_config,
        )
        file = factory.create_file_storage_mock()

        # Mock ModelManager
        mock_model_manager = mock_model_manager_class.return_value
        mock_model_instance = MagicMock()
        mock_model_instance.invoke_speech2text.return_value = "Transcribed text"
        mock_model_manager.get_default_model_instance.return_value = mock_model_instance

        # Act
        result = AudioService.transcript_asr(app_model=app, file=file, session=MagicMock(), end_user="user-123")

        # Assert
        assert result == {"text": "Transcribed text"}
        mock_model_instance.invoke_speech2text.assert_called_once()
        mock_model_manager_class.assert_called_once_with(tenant_id=app.tenant_id, user_id="user-123")

    @patch("services.audio_service.ModelManager.for_tenant", autospec=True)
    @patch("services.audio_service.AgentRosterService", autospec=True)
    @patch("services.audio_service.ModelManager.for_tenant", autospec=True)
    def test_transcript_asr_success_published_agent_mode(
        self,
        mock_model_manager_class,
        mock_roster_service_class,
        factory: AudioServiceTestDataFactory,
    ):
        app = factory.create_app_mock(mode=AppMode.AGENT)
        file = factory.create_file_storage_mock()
        agent_soul = AgentSoulConfig.model_validate({"app_features": {"speech_to_text": {"enabled": True}}})
        mock_roster_service_class.return_value.get_published_agent_soul_for_app.return_value = agent_soul
        mock_model_instance = MagicMock()
        mock_model_instance.invoke_speech2text.return_value = "Published Agent transcript"
        mock_model_manager_class.return_value.get_default_model_instance.return_value = mock_model_instance

        result = AudioService.transcript_asr(app_model=app, file=file, session=MagicMock(), end_user="end-user-1")

        assert result == {"text": "Published Agent transcript"}
        mock_roster_service_class.return_value.get_published_agent_soul_for_app.assert_called_once_with(
            tenant_id=app.tenant_id,
            app_id=app.id,
        )

    @patch("services.audio_service.AgentRosterService", autospec=True)
    @patch("services.audio_service.ModelManager.for_tenant", autospec=True)
    def test_transcript_asr_legacy_agent_falls_back_to_app_model_config(
        self,
        mock_model_manager_class,
        mock_roster_service_class,
        factory: AudioServiceTestDataFactory,
    ):
        app_model_config = factory.create_app_model_config_mock(speech_to_text_dict={"enabled": True})
        app = factory.create_app_mock(mode=AppMode.AGENT, app_model_config=app_model_config)
        file = factory.create_file_storage_mock()
        mock_roster_service_class.return_value.get_published_agent_soul_for_app.return_value = None
        mock_model_instance = MagicMock()
        mock_model_instance.invoke_speech2text.return_value = "Legacy Agent transcript"
        mock_model_manager_class.return_value.get_default_model_instance.return_value = mock_model_instance

        result = AudioService.transcript_asr(app_model=app, file=file, session=MagicMock())

        assert result == {"text": "Legacy Agent transcript"}

    @patch("services.audio_service.ModelManager.for_tenant", autospec=True)
    def test_transcript_agent_asr_uses_agent_soul_feature(
        self, mock_model_manager_class, factory: AudioServiceTestDataFactory
    ):
        app = factory.create_app_mock(mode=AppMode.AGENT)
        file = factory.create_file_storage_mock()
        agent_soul = AgentSoulConfig.model_validate({"app_features": {"speech_to_text": {"enabled": True}}})
        mock_model_instance = MagicMock()
        mock_model_instance.invoke_speech2text.return_value = "Agent transcript"
        mock_model_manager_class.return_value.get_default_model_instance.return_value = mock_model_instance

        result = AudioService.transcript_agent_asr(
            app_model=app,
            agent_soul=agent_soul,
            file=file,
            session=MagicMock(),
            end_user="account-1",
        )

        assert result == {"text": "Agent transcript"}
        mock_model_manager_class.assert_called_once_with(tenant_id=app.tenant_id, user_id="account-1")

    @pytest.mark.parametrize(
        "agent_soul",
        [
            AgentSoulConfig(),
            AgentSoulConfig.model_validate({"app_features": {"speech_to_text": {"enabled": False}}}),
        ],
    )
    def test_transcript_agent_asr_rejects_disabled_feature(
        self, factory: AudioServiceTestDataFactory, agent_soul: AgentSoulConfig
    ):
        app = factory.create_app_mock(mode=AppMode.AGENT)
        file = factory.create_file_storage_mock()

        with pytest.raises(SpeechToTextDisabledServiceError):
            AudioService.transcript_agent_asr(app_model=app, agent_soul=agent_soul, file=file, session=MagicMock())

    @patch("services.audio_service.ModelManager.for_tenant", autospec=True)
    def test_transcript_agent_asr_preserves_legacy_feature_fallback(
        self, mock_model_manager_class, factory: AudioServiceTestDataFactory
    ):
        app_model_config = factory.create_app_model_config_mock(speech_to_text_dict={"enabled": True})
        app_model_config.to_dict.return_value = {"speech_to_text": {"enabled": True}}
        app = factory.create_app_mock(mode=AppMode.AGENT, app_model_config=app_model_config)
        file = factory.create_file_storage_mock()
        mock_model_instance = MagicMock()
        mock_model_instance.invoke_speech2text.return_value = "Legacy feature transcript"
        mock_model_manager_class.return_value.get_default_model_instance.return_value = mock_model_instance

        result = AudioService.transcript_agent_asr(
            app_model=app,
            agent_soul=AgentSoulConfig(),
            file=file,
            session=MagicMock(),
        )

        assert result == {"text": "Legacy feature transcript"}

    def test_transcript_agent_asr_soul_disabled_overrides_legacy_feature(self, factory: AudioServiceTestDataFactory):
        app_model_config = factory.create_app_model_config_mock(speech_to_text_dict={"enabled": True})
        app_model_config.to_dict.return_value = {"speech_to_text": {"enabled": True}}
        app = factory.create_app_mock(mode=AppMode.AGENT, app_model_config=app_model_config)
        file = factory.create_file_storage_mock()
        agent_soul = AgentSoulConfig.model_validate({"app_features": {"speech_to_text": {"enabled": False}}})

        with pytest.raises(SpeechToTextDisabledServiceError):
            AudioService.transcript_agent_asr(app_model=app, agent_soul=agent_soul, file=file, session=MagicMock())

    def test_transcript_asr_raises_error_when_feature_disabled_chat_mode(self, factory: AudioServiceTestDataFactory):
        """Test that ASR raises error when speech-to-text is disabled in CHAT mode."""
        # Arrange
        app_model_config = factory.create_app_model_config_mock(speech_to_text_dict={"enabled": False})
        app = factory.create_app_mock(
            mode=AppMode.CHAT,
            app_model_config=app_model_config,
        )
        file = factory.create_file_storage_mock()

        # Act & Assert
        with pytest.raises(SpeechToTextDisabledServiceError):
            AudioService.transcript_asr(app_model=app, file=file, session=MagicMock())

    def test_transcript_asr_raises_error_when_no_file_uploaded(self, factory: AudioServiceTestDataFactory):
        """Test that ASR raises error when no file is uploaded."""
        # Arrange
        app_model_config = factory.create_app_model_config_mock(speech_to_text_dict={"enabled": True})
        app = factory.create_app_mock(
            mode=AppMode.CHAT,
            app_model_config=app_model_config,
        )

        # Act & Assert
        with pytest.raises(NoAudioUploadedServiceError):
            AudioService.transcript_asr(app_model=app, file=None, session=MagicMock())

    def test_transcript_asr_raises_error_for_unsupported_audio_type(self, factory: AudioServiceTestDataFactory):
        """Test that ASR raises error for unsupported audio file types."""
        # Arrange
        app_model_config = factory.create_app_model_config_mock(speech_to_text_dict={"enabled": True})
        app = factory.create_app_mock(
            mode=AppMode.CHAT,
            app_model_config=app_model_config,
        )
        file = factory.create_file_storage_mock(mimetype="video/mp4")

        # Act & Assert
        with pytest.raises(UnsupportedAudioTypeServiceError):
            AudioService.transcript_asr(app_model=app, file=file, session=MagicMock())

    def test_transcript_asr_raises_error_for_large_file(self, factory: AudioServiceTestDataFactory):
        """Test that ASR raises error when file exceeds size limit (30MB)."""
        # Arrange
        app_model_config = factory.create_app_model_config_mock(speech_to_text_dict={"enabled": True})
        app = factory.create_app_mock(
            mode=AppMode.CHAT,
            app_model_config=app_model_config,
        )
        # Create file larger than 30MB
        large_content = b"x" * (31 * 1024 * 1024)
        file = factory.create_file_storage_mock(content=large_content)

        # Act & Assert
        with pytest.raises(AudioTooLargeServiceError, match="Audio size larger than 30 mb"):
            AudioService.transcript_asr(app_model=app, file=file, session=MagicMock())

    @patch("services.audio_service.ModelManager.for_tenant", autospec=True)
    def test_transcript_asr_raises_error_when_no_model_instance(
        self, mock_model_manager_class, factory: AudioServiceTestDataFactory
    ):
        """Test that ASR raises error when no model instance is available."""
        # Arrange
        app_model_config = factory.create_app_model_config_mock(speech_to_text_dict={"enabled": True})
        app = factory.create_app_mock(
            mode=AppMode.CHAT,
            app_model_config=app_model_config,
        )
        file = factory.create_file_storage_mock()

        # Mock ModelManager to return None
        mock_model_manager = mock_model_manager_class.return_value
        mock_model_manager.get_default_model_instance.return_value = None

        # Act & Assert
        with pytest.raises(ProviderNotSupportSpeechToTextServiceError):
            AudioService.transcript_asr(app_model=app, file=file, session=MagicMock())
