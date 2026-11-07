from graphon.file import File, FileTransferMethod, FileType, FileUploadConfig


def test_file_to_dict():
    file = File(
        file_id="file1",
        tenant_id="tenant1",
        file_type=FileType.IMAGE,
        transfer_method=FileTransferMethod.REMOTE_URL,
        remote_url="https://example.com/image1.jpg",
        storage_key="storage_key",
    )

    file_dict = file.to_dict()
    assert "_storage_key" not in file_dict
    assert "url" in file_dict


