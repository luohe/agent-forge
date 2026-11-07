import io
import logging

from sqlalchemy.orm import Session
from werkzeug.datastructures import FileStorage

from constants import AUDIO_EXTENSIONS
from core.model_manager import ModelManager
from graphon.model_runtime.entities.model_entities import ModelType
from models.model import App
from services.errors.audio import (
    AudioTooLargeServiceError,
    NoAudioUploadedServiceError,
    ProviderNotSupportSpeechToTextServiceError,
    SpeechToTextDisabledServiceError,
    UnsupportedAudioTypeServiceError,
)

FILE_SIZE = 30
FILE_SIZE_LIMIT = FILE_SIZE * 1024 * 1024

logger = logging.getLogger(__name__)


class AudioService:
    @classmethod
    def transcript_asr(
        cls,
        app_model: App,
        file: FileStorage | None,
        *,
        session: Session,
        end_user: str | None = None,
    ) -> dict[str, str]:
        """Transcribe audio after enforcing the effective feature configuration.

        Published Agent Apps use their active Agent Soul. Historical Agent Apps
        without a backing roster Agent retain the legacy AppModelConfig fallback.

        Raises:
            SpeechToTextDisabledServiceError: If the effective feature configuration disables STT.
        """
        app_model_config = app_model.app_model_config_with_session(session=session)
        if not app_model_config:
            raise SpeechToTextDisabledServiceError()

        if not app_model_config.speech_to_text_dict["enabled"]:
            raise SpeechToTextDisabledServiceError()

        return cls._invoke_speech_to_text(app_model=app_model, file=file, end_user=end_user)

    @classmethod
    def _invoke_speech_to_text(
        cls, app_model: App, file: FileStorage | None, end_user: str | None = None
    ) -> dict[str, str]:
        if file is None:
            raise NoAudioUploadedServiceError()

        extension = file.mimetype
        if extension not in [f"audio/{ext}" for ext in AUDIO_EXTENSIONS]:
            raise UnsupportedAudioTypeServiceError()

        file_content = file.stream.read()
        file_size = len(file_content)

        if file_size > FILE_SIZE_LIMIT:
            message = f"Audio size larger than {FILE_SIZE} mb"
            raise AudioTooLargeServiceError(message)

        model_manager = ModelManager.for_tenant(tenant_id=app_model.tenant_id, user_id=end_user)
        model_instance = model_manager.get_default_model_instance(
            tenant_id=app_model.tenant_id, model_type=ModelType.SPEECH2TEXT
        )
        if model_instance is None:
            raise ProviderNotSupportSpeechToTextServiceError()

        buffer = io.BytesIO(file_content)
        buffer.name = "temp.mp3"

        return {"text": model_instance.invoke_speech2text(file=buffer)}
