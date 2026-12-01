import unittest
from unittest.mock import MagicMock, patch

from sqlalchemy.orm import Session
from sqlglot import parse_one

from app.services import sql_query_service as service


class SqlQueryServiceTests(unittest.TestCase):
    def make_db(self, rows=()):
        db = MagicMock(spec=Session)
        result = db.execute.return_value
        result.__enter__.return_value = result
        result.mappings.return_value.fetchmany.return_value = rows
        return db, result

    def test_validate_cleans_fences_and_comments_without_adding_limit(self):
        sql = service.validate_sql("```SQL\nSELECT id /* note */ FROM products;\n```")
        self.assertEqual(sql, "SELECT id FROM products")

    def test_validate_caps_only_outer_limit(self):
        sql = service.validate_sql(
            "SELECT id FROM (SELECT id FROM products LIMIT 500) AS p LIMIT 1000"
        )
        query = parse_one(sql, read="mysql")
        self.assertEqual(query.args["limit"].expression.this, "200")
        inner = query.args["from_"].this.this
        self.assertEqual(inner.args["limit"].expression.this, "500")

    def test_validate_accepts_allowed_functions_and_logical_conditions(self):
        service.validate_sql(
            "SELECT COALESCE(SUM(amount), 0), COUNT(*) FROM orders "
            "WHERE (status = 'paid' OR status = 'shipped') AND quantity > 0"
        )

    def test_invalid_queries_never_reach_database(self):
        invalid_queries = (
            "",
            "SELECT FROM",
            "SELECT id FROM products; SELECT id FROM orders",
            "DELETE FROM products",
            "SELECT 1",
            "SELECT id FROM users",
            "SELECT id FROM other_db.products",
            "SELECT id FROM products WHERE id IN (SELECT id FROM users)",
            "SELECT SLEEP(1) FROM products",
            "SELECT id FROM products WHERE id IN (SELECT SLEEP(1) FROM orders)",
            "SELECT id FROM products FOR UPDATE",
            "SELECT id INTO OUTFILE '/tmp/products' FROM products",
            "WITH p AS (SELECT id FROM products) SELECT id FROM p",
            "SELECT id FROM products UNION SELECT id FROM orders",
            "SELECT /*+ MAX_EXECUTION_TIME(1000) */ id FROM products",
            "SELECT @value FROM products",
            "SELECT @@version FROM products",
            "SELECT id FROM products LIMIT -1",
            "SELECT id FROM products LIMIT 1.5",
            "SELECT id FROM products LIMIT ?",
        )
        for sql in invalid_queries:
            with self.subTest(sql=sql):
                db, _ = self.make_db()
                with self.assertRaises(ValueError):
                    service.execute_select(db, sql)
                db.execute.assert_not_called()

    def test_execute_parses_once_and_adds_timeout(self):
        db, result = self.make_db([{"id": 1}])
        with patch.object(service, "parse", wraps=service.parse) as parse:
            sql, rows, truncated = service.execute_select(db, "SELECT id FROM products")
        self.assertEqual(parse.call_count, 1)
        self.assertIn("SELECT /*+ MAX_EXECUTION_TIME(5000) */", sql)
        self.assertEqual(str(db.execute.call_args.args[0]), sql)
        self.assertEqual(rows, [{"id": 1}])
        self.assertFalse(truncated)
        result.__exit__.assert_called_once()

    def test_execute_limit_policy(self):
        cases = (
            ("", 20, 20),
            ("", 8, 8),
            ("", 1000, 200),
            ("", -5, 0),
            (" LIMIT 0", 20, 0),
            (" LIMIT 5", 20, 5),
            (" LIMIT 50", 10, 50),  # 参数只提供默认值，不覆盖 SQL 的 LIMIT。
            (" LIMIT 1000", 20, 200),
            (" LIMIT 5 OFFSET 3", 20, 5),
        )
        for suffix, default, expected in cases:
            with self.subTest(suffix=suffix, default=default):
                db, result = self.make_db()
                sql, _, truncated = service.execute_select(
                    db, f"SELECT id FROM products{suffix}", limit=default
                )
                query = parse_one(sql, read="mysql")
                self.assertEqual(int(query.args["limit"].expression.this), expected)
                if "OFFSET" in suffix:
                    self.assertEqual(query.args["offset"].expression.this, "3")
                result.mappings.return_value.fetchmany.assert_called_once_with(expected)
                self.assertFalse(truncated)

    def test_default_limit_does_not_limit_aggregate_input(self):
        db, _ = self.make_db([{"total": 300}])
        sql, rows, _ = service.execute_select(db, "SELECT COUNT(*) AS total FROM orders")
        self.assertEqual(sql.count("LIMIT"), 1)
        self.assertTrue(sql.endswith("FROM orders LIMIT 20"))
        self.assertEqual(rows, [{"total": 300}])

    def test_full_result_is_marked_as_possibly_truncated(self):
        db, _ = self.make_db([{"id": 1}, {"id": 2}])
        _, _, truncated = service.execute_select(db, "SELECT id FROM products LIMIT 2")
        self.assertTrue(truncated)

    def test_database_error_is_wrapped(self):
        db, _ = self.make_db()
        error = RuntimeError("database unavailable")
        db.execute.side_effect = error
        with self.assertLogs(service.logger, level="ERROR"):
            with self.assertRaisesRegex(ValueError, "查询执行失败") as caught:
                service.execute_select(db, "SELECT id FROM products")
        self.assertIs(caught.exception.__cause__, error)

    def test_result_is_closed_on_read_error(self):
        db, result = self.make_db()
        result.mappings.return_value.fetchmany.side_effect = RuntimeError("read failed")
        with self.assertLogs(service.logger, level="ERROR"):
            with self.assertRaises(ValueError):
                service.execute_select(db, "SELECT id FROM products")
        result.__exit__.assert_called_once()


if __name__ == "__main__":
    unittest.main()
