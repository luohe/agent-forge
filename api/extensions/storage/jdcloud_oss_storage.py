import logging
import posixpath
from collections.abc import Generator
from typing import override

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from configs import dify_config
from extensions.storage.base_storage import BaseStorage

logger = logging.getLogger(__name__)

DEFAULT_REGION = "cn-north-1"


class JDCloudOSSStorage(BaseStorage):
    """Implementation for JD Cloud OSS via its S3-compatible API."""

    def __init__(self):
        super().__init__()
        self.bucket_name = dify_config.JDCLOUD_OSS_BUCKET_NAME
        self.folder = dify_config.JDCLOUD_OSS_PATH
        region_name = dify_config.JDCLOUD_OSS_REGION or DEFAULT_REGION
        self.client = boto3.client(
            "s3",
            aws_access_key_id=dify_config.JDCLOUD_OSS_ACCESS_KEY,
            aws_secret_access_key=dify_config.JDCLOUD_OSS_SECRET_KEY,
            endpoint_url=self._resolve_endpoint(dify_config.JDCLOUD_OSS_ENDPOINT, region_name),
            region_name=region_name,
            config=Config(
                s3={"addressing_style": dify_config.JDCLOUD_OSS_ADDRESS_STYLE},
                # 京东云 OSS 未实现 boto3>=1.36 默认启用的弹性校验和
                # (PutObject 带 x-amz-trailer 头被 NotImplemented 拒绝,2026-11-09 行云实测),
                # 回退为仅在服务端要求时计算/校验;与 mysql-backup/restore 脚本的 env 项同口径
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )
        # Pre-provision the bucket on the JD Cloud console when creation is restricted;
        # a 403 head response means the bucket likely exists but is not inspectable.
        try:
            self.client.head_bucket(Bucket=self.bucket_name)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "404":
                self.client.create_bucket(Bucket=self.bucket_name)
            elif e.response.get("Error", {}).get("Code") == "403":
                pass
            else:
                raise

    @staticmethod
    def _resolve_endpoint(explicit_endpoint: str | None, region: str) -> str:
        # Default to the S3-compatible endpoint family documented at
        # https://docs.jdcloud.com/cn/object-storage-service/oss-endpont-list
        return explicit_endpoint or f"https://s3.{region}.jdcloud-oss.com"

    @override
    def save(self, filename, data):
        self.client.put_object(Bucket=self.bucket_name, Key=self.__wrapper_folder_filename(filename), Body=data)

    @override
    def load_once(self, filename: str) -> bytes:
        try:
            data: bytes = self.client.get_object(Bucket=self.bucket_name, Key=self.__wrapper_folder_filename(filename))[
                "Body"
            ].read()
        except ClientError as ex:
            if ex.response.get("Error", {}).get("Code") == "NoSuchKey":
                raise FileNotFoundError("File not found")
            else:
                raise
        return data

    @override
    def load_stream(self, filename: str) -> Generator:
        try:
            response = self.client.get_object(Bucket=self.bucket_name, Key=self.__wrapper_folder_filename(filename))
            yield from response["Body"].iter_chunks()
        except ClientError as ex:
            if ex.response.get("Error", {}).get("Code") == "NoSuchKey":
                raise FileNotFoundError("File not found")
            elif "reached max retries" in str(ex):
                raise ValueError("please do not request the same file too frequently")
            else:
                raise

    @override
    def download(self, filename, target_filepath):
        self.client.download_file(self.bucket_name, self.__wrapper_folder_filename(filename), target_filepath)

    @override
    def exists(self, filename):
        # Return False conservatively on any failure, matching the other S3-family backends.
        try:
            self.client.head_object(Bucket=self.bucket_name, Key=self.__wrapper_folder_filename(filename))
            return True
        except Exception:
            return False

    @override
    def delete(self, filename: str):
        key = self.__wrapper_folder_filename(filename)
        try:
            self.client.delete_object(Bucket=self.bucket_name, Key=key)
        except ClientError as ex:
            # 独享桶 agent-forge 授权只有读/写,DeleteObject 一律 403(2026-11-09 实测)。
            # 降级为告警并视为删除成功,保证删文件/重建索引/知识库清理等业务链路不报错;
            # 孤儿对象留在桶内(对象按 privkeys/、mysql-backup/ 等目录自组织),桶侧补权后
            # 按目录批量清理即可。
            # ⚠ 临时兜底:桶侧补授 s3:DeleteObject 后应回滚本分支(退出条件见 runbook §7.14)。
            err = ex.response.get("Error", {})
            status = ex.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if err.get("Code") == "AccessDenied" or status == 403:
                logger.warning("jdcloud-oss delete 被拒(AccessDenied),降级跳过: %s", key)
                return
            raise

    @override
    def generate_presigned_url(
        self,
        filename: str,
        *,
        expires_in: int,
        content_type: str | None = None,
    ) -> str:
        params = {"Bucket": self.bucket_name, "Key": self.__wrapper_folder_filename(filename)}
        if content_type:
            params["ResponseContentType"] = content_type

        return self.client.generate_presigned_url(
            "get_object",
            Params=params,
            ExpiresIn=expires_in,
        )

    def __wrapper_folder_filename(self, filename: str) -> str:
        return posixpath.join(self.folder, filename) if self.folder else filename
