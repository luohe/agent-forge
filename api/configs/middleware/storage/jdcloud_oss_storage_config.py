from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings


class JDCloudOSSStorageConfig(BaseSettings):
    """
    Configuration settings for JD Cloud Object Storage Service (OSS).

    JD Cloud OSS exposes an S3-compatible API on ``*.jcloudcs.com`` endpoints,
    so the storage implementation talks to it through the existing boto3 dependency.
    """

    JDCLOUD_OSS_BUCKET_NAME: str | None = Field(
        description="Name of the JD Cloud OSS bucket to store and retrieve objects",
        default=None,
    )

    JDCLOUD_OSS_ACCESS_KEY: str | None = Field(
        description="Access key ID for authenticating with JD Cloud OSS",
        default=None,
    )

    JDCLOUD_OSS_SECRET_KEY: str | None = Field(
        description="Secret access key for authenticating with JD Cloud OSS",
        default=None,
    )

    JDCLOUD_OSS_ENDPOINT: str | None = Field(
        description="URL of the JD Cloud OSS endpoint. "
        "Leave empty to derive it from JDCLOUD_OSS_REGION as 'https://s3.<region>.jdcloud-oss.com'. "
        "Use the 's3-internal.<region>.jdcloud-oss.com' variant for in-VPC access.",
        default=None,
    )

    JDCLOUD_OSS_REGION: str | None = Field(
        description="JD Cloud region where the bucket is located (e.g., 'cn-north-1')",
        default="cn-north-1",
    )

    JDCLOUD_OSS_ADDRESS_STYLE: Literal["auto", "virtual", "path"] = Field(
        description="S3 addressing style passed to boto3 ('auto', 'path', or 'virtual'). "
        "The JD Cloud docs recommend BucketName.Endpoint (virtual) style, which boto3's 'auto' default selects.",
        default="auto",
    )

    JDCLOUD_OSS_PATH: str | None = Field(
        description="Base path within the bucket to store objects (e.g., 'my-app-data/')",
        default=None,
    )
