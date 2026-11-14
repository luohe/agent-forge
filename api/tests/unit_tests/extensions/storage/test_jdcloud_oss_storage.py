from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from extensions.storage.jdcloud_oss_storage import JDCloudOSSStorage


def _build_storage(folder: str | None = None) -> JDCloudOSSStorage:
    storage = JDCloudOSSStorage.__new__(JDCloudOSSStorage)
    storage.bucket_name = "test-bucket"
    storage.folder = folder
    storage.client = MagicMock()
    return storage


def test_resolve_endpoint_prefers_explicit_value() -> None:
    assert (
        JDCloudOSSStorage._resolve_endpoint("https://s3-internal.cn-east-2.jdcloud-oss.com", "cn-east-2")
        == "https://s3-internal.cn-east-2.jdcloud-oss.com"
    )


def test_resolve_endpoint_derives_from_region() -> None:
    assert JDCloudOSSStorage._resolve_endpoint(None, "cn-north-1") == "https://s3.cn-north-1.jdcloud-oss.com"


def test_save_without_folder() -> None:
    storage = _build_storage()

    storage.save("upload_files/tenant/a.png", b"data")

    storage.client.put_object.assert_called_once_with(
        Bucket="test-bucket", Key="upload_files/tenant/a.png", Body=b"data"
    )


def test_save_wraps_folder_prefix() -> None:
    storage = _build_storage(folder="app-data")

    storage.save("a.png", b"data")

    storage.client.put_object.assert_called_once_with(Bucket="test-bucket", Key="app-data/a.png", Body=b"data")


def test_load_once_raises_file_not_found_on_missing_key() -> None:
    storage = _build_storage()
    storage.client.get_object.side_effect = ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")

    with pytest.raises(FileNotFoundError):
        storage.load_once("missing.png")


def test_generate_presigned_url_with_folder() -> None:
    storage = _build_storage(folder="app-data")
    storage.client.generate_presigned_url.return_value = "https://oss.cn-north-1.jcloudcs.com/signed"

    result = storage.generate_presigned_url(
        "upload_files/tenant/icon.png",
        expires_in=300,
        content_type="image/png",
    )

    assert result == "https://oss.cn-north-1.jcloudcs.com/signed"
    storage.client.generate_presigned_url.assert_called_once_with(
        "get_object",
        Params={
            "Bucket": "test-bucket",
            "Key": "app-data/upload_files/tenant/icon.png",
            "ResponseContentType": "image/png",
        },
        ExpiresIn=300,
    )


def test_exists_returns_false_on_head_failure() -> None:
    storage = _build_storage()
    storage.client.head_object.side_effect = ClientError({"Error": {"Code": "404"}}, "HeadObject")

    assert storage.exists("missing.png") is False


def test_delete_delegates_to_client() -> None:
    storage = _build_storage(folder="app-data")

    storage.delete("a.png")

    storage.client.delete_object.assert_called_once_with(Bucket="test-bucket", Key="app-data/a.png")
