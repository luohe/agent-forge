"""Generic S3-compatible object-store client factory (backend-agnostic).

Agent workspace-backup 与 JD Cloud 统一存储后端共享同一份 client 构造常识。
任何 boto3-S3-compatible 端点（JD Cloud OSS / AWS S3 / 阿里 OSS / 腾讯 COS /
MinIO …）都能用本工厂建出同一语义的 client。

只固化 S3 兼容型的最小公共姿势（不是某家厂商的死适配）:
- ``addressing_style=path``: 京东要求，AWS/MinIO/阿里/腾讯 S3-compat 同样支持;
- ``request_checksum_calculation/response_checksum_validation = "when_required"``:
  boto3>=1.36 起部分新镜像不支持弹性校验和, 通用稳妥值。
默认 endpoint 不推导（调用方必须在构造侧给出, 不同后端 endpoint 语义不同,在此不统一猜测）。
"""

from __future__ import annotations

from typing import Any

import boto3
from botocore.client import Config


def build_s3_client(
    *,
    access_key: str,
    secret_key: str,
    endpoint: str,
    region: str,
    addressing_style: str = "path",
) -> Any:
    """Build a boto3 S3-compatible client for an explicit endpoint.

    Construction is cheap (no bucket ping) — the caller may choose to HEAD the
    bucket itself when early-fail matters (e.g. JDCloudOSSStorage provisions the
    bucket on first use; the workspace-backup path builds lazily once per process).

    ``addressing_style`` defaults to ``path`` (S3-compat safe denominator; JD
    Cloud requires it, AWS/MinIO/Aliyun/Tencent all accept it); callers with a
    legacy preference pass their own config value to keep behavior identical.
    """
    return boto3.client(
        "s3",
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        endpoint_url=endpoint,
        region_name=region,
        config=Config(
            s3={"addressing_style": addressing_style},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )
