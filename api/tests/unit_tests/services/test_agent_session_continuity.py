"""agent_session_continuity.find_session_by_conversation_key unit tests.

不走真实 DB,验证 SQL 构造与结果提取。集成路径在 PG 集成测试覆盖(决策 8)。
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from services.agent_session_continuity import find_session_by_conversation_key


@pytest.fixture
def session() -> MagicMock:
    return MagicMock()


class TestScopeGuard:
    def test_unsupported_scope_returns_none(self, session):
        result = find_session_by_conversation_key(
            session,
            scope="chat",  # type: ignore[arg-type]
            conversation_key="trigger:tid",
            tenant_id="t",
            app_id="a",
            within_seconds=60,
        )
        assert result is None
        session.execute.assert_not_called()

    def test_empty_conversation_key_returns_none(self, session):
        result = find_session_by_conversation_key(
            session,
            scope="trigger",
            conversation_key="",
            tenant_id="t",
            app_id="a",
            within_seconds=60,
        )
        assert result is None
        session.execute.assert_not_called()


class TestLookup:
    def test_returns_session_id_when_match_found(self, session):
        session.execute.return_value.first.return_value = ("sess-old",)

        result = find_session_by_conversation_key(
            session,
            scope="trigger",
            conversation_key="trigger:tid",
            tenant_id="t",
            app_id="a",
            within_seconds=60,
        )
        assert result == "sess-old"

    def test_returns_none_when_no_row(self, session):
        session.execute.return_value.first.return_value = None

        result = find_session_by_conversation_key(
            session,
            scope="trigger",
            conversation_key="trigger:tid",
            tenant_id="t",
            app_id="a",
            within_seconds=60,
        )
        assert result is None

    def test_statement_filters_by_tenant_app_key(self, session):
        """编译 SQL 字符串,粗略断言过滤列与排序方向。

        这是廉价的回归:有人手抖把 tenant/app 过滤删掉时立即报警,而不必走 PG。
        """
        session.execute.return_value.first.return_value = None

        find_session_by_conversation_key(
            session,
            scope="trigger",
            conversation_key="trigger:tid",
            tenant_id="t",
            app_id="a",
            within_seconds=1800,
        )

        assert session.execute.call_count == 1
        stmt = session.execute.call_args.args[0]
        sql = str(stmt.compile(compile_kwargs={"literal_binds": False}))

        assert "tenant_id" in sql
        assert "app_id" in sql
        assert "conversation_key" in sql
        assert "status" in sql
        assert "finished_at" in sql
        assert "DESC" in sql.upper()
        assert "LIMIT" in sql.upper()

    def test_statement_covers_running_anchor_rows(self, session):
        """窄锁审计模型(决策 6 修订):RUNNING 锚点行也是反查候选。

        锁内先锚(status=running,finished_at NULL)、锁外 run;并发后继必须在锚点
        尚未 succeeded 时就能看到该分配,因此过滤为 status IN (running, succeeded),
        时间窗与排序走 coalesce(finished_at, created_at)。
        """
        session.execute.return_value.first.return_value = ("sess-anchor",)

        result = find_session_by_conversation_key(
            session,
            scope="trigger",
            conversation_key="trigger:tid",
            tenant_id="t",
            app_id="a",
            within_seconds=1800,
        )

        assert result == "sess-anchor"
        stmt = session.execute.call_args.args[0]
        sql = str(stmt.compile(compile_kwargs={"literal_binds": False}))
        assert " IN " in sql.upper()
        assert "COALESCE" in sql.upper()
        assert "created_at" in sql
