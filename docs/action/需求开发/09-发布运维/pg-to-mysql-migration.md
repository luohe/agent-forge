# PG → MySQL 存量数据迁库方案

> 状态: 已完成 | 日期: 2026-11-04

已完成调研并实测通过(本地 dev 数据 138 张表全量校验一致);实际迁库执行与 CI 补强见文末待办。
适用范围:运维/上线;脚本位于 `scripts/pg_to_mysql/copy_pg_to_mysql.py`。
上游:无(本方案是基础设施迁移,不走 PRD);关联 commit `7c5bfe24`(遗留迁移 MySQL 兼容修复)。

## 结论

PG 存全量数据可无损搬到 MySQL。唯一"按设计丢弃"的精度是 `sa.Float` 声明的
15 个指标列(PG double precision → MySQL FLOAT 32 位单精度),这是模型层既有的
方言降级,fresh MySQL 部署从第一天起就是这个语义,非迁移引入。

## 前提条件

1. **同一套加密密钥**:`SECRET_KEY` 等所有加密配置保持原值。`wrapped_capture`、
   provider 凭据等密文列以原字节复制,密钥不动 => 解密自然透明。
2. **MySQL 库用 `utf8mb4_bin` 创建**:保持 PG 的大小写敏感等值/排序语义
   (`api_tokens.token` 若用 `utf8mb4_xxx_ci` 会变成大小写不敏感比较,属于认证级缺陷)。
   项目内 `docker/docker-compose.middleware.yaml` 的 `db_mysql` 服务已固定
   `--collation-server=utf8mb4_bin`(容器初始化建库自动继承);使用外部 MySQL 时须手工:
   ```sql
   CREATE DATABASE dify CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
   ```
3. **目标库先用 `flask db upgrade`** 建到与 PG 相同 head(不要先写业务数据)。
4. 迁移窗口内 **停掉 api / worker / beat** 等所有写者(PG 侧只读即可,无需停库)。

## 执行步骤

```bash
# 1) 建库 + DDL(使用 db 修复后的代码,即 commit 7c5bfe24 及以后)
DB_TYPE=mysql DB_HOST=... DB_PORT=... DB_DATABASE=dify DB_USERNAME=... DB_PASSWORD=... \
  uv run --project api flask db upgrade

# 2) 全量复制 + 双向校验(在 api 目录的 venv 里跑)
cd api && uv run python ../scripts/pg_to_mysql/copy_pg_to_mysql.py \
  --pg "postgresql://postgres:***@<pg-host>:5432/dify" \
  --mysql "mysql+pymysql://<user>:***@<mysql-host>:3306/dify?charset=utf8mb4"
# 任一表行数/哈希不一致立即 exit=1 并打印差异表名;全部通过打印 "全量校验通过"

# 3) 切换:DB_* 指向 MySQL,启动 api/worker,跑冒烟(/health、登录、provider 凭据解密、
#    agent 预览会话)

# 4) 回滚:DB_* 切回 PG 重启即可——整个迁移过程 PG 侧从未被写入。
```

## 脚本的规范化口径(校验时对齐的方言差异,均非数据损失)

| 项 | PG | MySQL | 处理 |
|---|---|---|---|
| 时间戳 | timestamp 微秒 | DATETIME(fsp=0) | 落库前显式截断到秒,按秒比对;`item_expires_at` 等业务时间戳是 bigint,不受影响 |
| timestamptz | 带时区 | 无时区 | 归一到 UTC naive(只发生于 `oauth_access_tokens` 4 列) |
| float | double precision | FLOAT 32 位 | 校验时双侧量化 float32 + 6 位有效数字比对 |
| jsonb/json | 归一化存储 | JSON 归一化存储 | 解析后 `sort_keys` 比对 |
| JSON null 标量 | 合法 | — | 落库为 SQL NULL(与 psycopg2 原有读取行为一致) |
| uuid | native uuid | char(36) | `str(uuid)`,与 ORM 生成格式一致 |
| 生成列 | `agents.roster_unique_name` | 同表达式的 STORED GENERATED | 插入时剔除、读回参与哈希(顺带验证生成表达式等价) |

布尔:MySQL 反射时 TINYINT(1) 读回 int,校验按列类型归一为 true/false。

## 实测记录(2026-11-04, 本地 dev PG → 独立 mysql:8.0 容器)

- 数据规模: 29MB,138 张可控表,1915 行。
- 结果: 138/138 行数一致、规范化哈希一致, `exit=0`。
- 排障过程中已固化到脚本的坑: `sql_require_primary_key` 需要 SUPER 权限(已去掉)、
  MySQL 生成列禁止显式插入(3105, 已剔除)、UUID/bool/float 规范化口径。

## 风险与限制

- **大库内存**:脚本按整表载入内存(本库 29MB 无压力;到数 GB 需改流式分页)。
- **加密列字节原样搬运**:已与 `SECRET_KEY` 锁定;切换环境时别把密钥一起换掉。
- **外部存储不在搬乘**:向量库(Weaviate 等)、文件存储(S3/磁盘)与库型无关,不动。
  知识库的 `index_struct` 元数据已复制,向量集合无需重建。
- **触发器/函数**:PG 里的 `uuidv7()` SQL 函数仅迁移内历史使用,运行时不依赖,忽略。
- **Redis/Celery 不在范围**:队列与缓存是瞬态,reload 即可;`celery_taskmeta` 已复制但可安全跳过。
- **plugin_daemon 是独立的第二套库**(Go/GORM,`dify_plugin`):应用库迁完后它仍在 PG,
  单独执行:① MySQL 建 `dify_plugin`(utf8mb4_bin) ② 让 daemon 以
  `PLUGIN_DAEMON_DB_*`(compose 覆盖项)指向 MySQL 起到自建 schema ③ 用同一复制脚本
  搬 PG `dify_plugin` 的数据(13 张表,无 bytea/jsonb)④ 重启 daemon。
- **CI 缺口**:CI 只跑 PG 离线 SQL + MySQL 在线升级;MySQL 离线与 downgrade 无覆盖,
  后续新迁移务必沿用方言分支写法(`_is_pg` / `existing_type` / 数据守卫用
  `isinstance(op.get_bind(), sa.engine.Connection)` 判离线)。

## 关联文档

- 发布运维: [docker-deployment.md](./docker-deployment.md)(容器化部署编排,DB 环境变量注入路径)
- 代码: `scripts/pg_to_mysql/copy_pg_to_mysql.py`(迁移+校验脚本)、`api/migrations/versions/`(commit `7c5bfe24` 的 4 处 MySQL 兼容修复)

## 后续待办(未在本方案范围)

- 补 CI: MySQL 离线 SQL 生成 + MySQL downgrade 用例。
- 决策: 是否把 `sa.Float` 列统一改为双精度(模型层改动,影响 fresh MySQL
  既有语义,需单独评估)。
- 文档: `docker/README.md` 里 DB_TYPE=mysql 的切换步骤(建议迁库真正执行后再写)。
