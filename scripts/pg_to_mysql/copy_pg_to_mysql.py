"""PG -> MySQL 存量数据迁移 + 双向校验脚本。

目标:把 dify 的 PostgreSQL 全量数据搬进已用 `flask db upgrade` 建好的 MySQL 空库,
并对每一张表做"行数 + 规范化哈希"双向比对,不一致即失败退出。

规范化说明(迁移语义对齐,不算数据丢失):
- PG timestamp 微秒 → MySQL DATETIME(fsp=0):落库前显式截断到秒,比 MySQL 的
  round-half-up 更可控,校验也按秒比对。`item_expires_at` 等业务时间戳列是
  bigint,不受影响。
- timestamptz → 归一到 UTC naive 再写(MySQL DATETIME 无时区)。
- PG native uuid → str(uuid)(小写 36 字符),与 MySQL CHAR(36) 与 ORM 写入格式一致。
- jsonb/json → MySQL JSON:两边都以"解析后的结构 + sort_keys"参与哈希,容忍
  key 顺序/空白差异;PG json 的 JSON null 标量会落库为 SQL NULL(与 psycopg2 读法一致)。

用法(在 api 目录、venv 内运行):
    python copy_pg_to_mysql.py --pg postgresql://... --mysql mysql+pymysql://... [--only a,b] [--skip a,b]

先决条件:目标 MySQL 库已为 utf8mb4_bin 且 `flask db upgrade` 到与 PG 相同 head。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from datetime import date, datetime, time, timezone
from decimal import Decimal
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects import mysql as sa_mysql
from sqlalchemy.dialects import postgresql as sa_pg

SKIP_ALWAYS = {"alembic_version"}
BATCH_SIZE = 1000


def is_json_type(coltype: sa.types.TypeEngine) -> bool:
    return isinstance(coltype, (sa.JSON, sa_mysql.JSON, sa_pg.JSONB, sa_pg.JSON))


def canon(value, coltype: sa.types.TypeEngine) -> str:
    """Every value must produce an identical canonical string on both sides."""
    if value is None:
        return "\x00"
    # MySQL 反射时 BOOLEAN 常退化为 TINYINT,读回 int 0/1;按列类型统一归为布尔
    if isinstance(coltype, sa.Boolean) or (
        isinstance(coltype, sa_mysql.TINYINT) and coltype.display_width == 1
    ):
        return "true" if bool(value) else "false"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "hex:" + bytes(value).hex()
    if isinstance(value, datetime):
        dt = value
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return "ts:" + dt.replace(microsecond=0).isoformat()
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return "dec:" + (str(int(value)) if value == value.to_integral_value() else repr(value))
    if isinstance(value, float):
        # 目标 MySQL 的 float 列均为 sa.Float→FLOAT(32 位单精度),与 PG double precision
        # 有预期精度差;按目标语义量化为 float32 后再取 6 位有效数字比对。
        return "flt:" + f"{struct.unpack('f', struct.pack('f', value))[0]:.6g}"
    if isinstance(value, UUID):
        return "str:" + str(value)
    if isinstance(value, (dict, list)) or is_json_type(coltype):
        if isinstance(value, str):
            value = json.loads(value)
        return "json:" + json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return "str:" + str(value)


def prepare_row_for_mysql(row: dict, table: sa.Table) -> dict:
    """Types the PyMySQL driver can't take are converted in place."""
    out = {}
    for key, value in row.items():
        if isinstance(value, UUID):
            value = str(value)
        elif isinstance(value, datetime):
            if value.tzinfo is not None:
                value = value.astimezone(timezone.utc).replace(tzinfo=None)
            # MySQL DATETIME fsp=0:截断到秒,避免 round-half-up 造成和 PG 不一致
            value = value.replace(microsecond=0)
        out[key] = value
    return out


def row_hash(table: sa.Table, rows: list[dict]) -> str:
    cols = list(table.columns)
    pk = [c.name for c in table.primary_key.columns] or [c.name for c in cols]
    lines = []
    ordered = sorted(rows, key=lambda r: [canon(r[k], table.columns[k].type) for k in pk])
    for row in ordered:
        lines.append("|".join(canon(row[c.name], c.type) for c in cols))
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pg", required=True)
    parser.add_argument("--mysql", required=True)
    parser.add_argument("--only", default="", help="仅迁移这些表(逗号分隔)")
    parser.add_argument("--skip", default="", help="额外跳过的表(逗号分隔)")
    args = parser.parse_args()

    pg_engine = sa.create_engine(args.pg, connect_args={"options": "-c timezone=UTC"})
    mysql_engine = sa.create_engine(args.mysql)
    pg_meta, my_meta = sa.MetaData(), sa.MetaData()
    pg_meta.reflect(bind=pg_engine)
    my_meta.reflect(bind=mysql_engine)

    only = {t for t in args.only.split(",") if t}
    skip = SKIP_ALWAYS | {t for t in args.skip.split(",") if t}
    names = sorted(pg_meta.tables.keys())
    names = [n for n in names if n not in skip and (not only or n in only)]

    # MySQL 生成列(如 agents.roster_unique_name)禁止显式写入;校验时仍读回比对,
    # 顺便验证两侧生成表达式等价。
    with mysql_engine.connect() as conn:
        generated = {
            (row[0], row[1])
            for row in conn.execute(
                sa.text(
                    "SELECT TABLE_NAME, COLUMN_NAME FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() "
                    "AND (EXTRA LIKE '%STORED GENERATED%' OR EXTRA LIKE '%VIRTUAL GENERATED%')"
                )
            )
        }

    failures: list[str] = []
    total_rows = 0
    total_bytes = 0
    for name in names:
        src, dst = pg_meta.tables[name], my_meta.tables.get(name)
        if dst is None:
            failures.append(f"{name}: 目标库缺表")
            continue
        src_cols = {c.name for c in src.columns}
        dst_cols = {c.name for c in dst.columns}
        if src_cols != dst_cols:
            failures.append(f"{name}: 列不一致 only_pg={sorted(src_cols - dst_cols)} only_mysql={sorted(dst_cols - src_cols)}")
            continue

        with pg_engine.connect() as conn:
            rows = [dict(r._mapping) for r in conn.execute(sa.select(src))]
        total_rows += len(rows)
        total_bytes += sum(len(repr(r)) for r in rows)

        with mysql_engine.begin() as conn:
            conn.execute(sa.text("SET FOREIGN_KEY_CHECKS=0"))
            conn.execute(dst.delete())
            for i in range(0, len(rows), BATCH_SIZE):
                batch = [
                    {k: v for k, v in prepare_row_for_mysql(r, src).items() if (name, k) not in generated}
                    for r in rows[i : i + BATCH_SIZE]
                ]
                if batch:
                    conn.execute(dst.insert(), batch)
            conn.execute(sa.text("SET FOREIGN_KEY_CHECKS=1"))

        with mysql_engine.connect() as conn:
            back = [dict(r._mapping) for r in conn.execute(sa.select(dst))]
        if len(back) != len(rows):
            failures.append(f"{name}: 行数不一致 pg={len(rows)} mysql={len(back)}")
            continue
        h_src, h_dst = row_hash(src, rows), row_hash(dst, back)
        status = "OK " if h_src == h_dst else "MISMATCH"
        print(f"[{status}] {name}: rows={len(rows)} hash={h_src[:12]}")
        if h_src != h_dst:
            failures.append(f"{name}: 内容哈希不一致 pg={h_src[:16]} mysql={h_dst[:16]}")

    print(f"\n迁移表 {len(names)} 张,行 {total_rows},~{total_bytes / 1024 / 1024:.1f}MB")
    if failures:
        print("\nFAILURES:")
        for f in failures:
            print("  -", f)
        return 1
    print("全量校验通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
