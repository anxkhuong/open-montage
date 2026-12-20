import sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "studio" / "server"))
import migrate, ops_health  # noqa: E402


class MigrationTests(unittest.TestCase):
    def test_repo_migrations_valid(self):
        migs = migrate.discover()
        self.assertGreaterEqual(len(migs), 1)
        self.assertIn("studio_projects", migs[0][2])

    def test_baseline_matches_schema_sql(self):
        import re
        src = (ROOT / "studio/server/pg_backend.py").read_text()
        tables = set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", src))
        base = migrate.discover()[0][2]
        for t in tables:
            self.assertIn(t, base)

    def test_gap_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "0002_x.sql").write_text("SELECT 1;")
            with self.assertRaises(ValueError):
                migrate.discover(Path(d))

    def test_bad_name_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "init.sql").write_text("SELECT 1;")
            with self.assertRaises(ValueError):
                migrate.discover(Path(d))


class ReadinessTests(unittest.TestCase):
    def test_all_ok(self):
        ok, rep = ops_health.run_checks({"a": lambda: {"ok": True}})
        self.assertTrue(ok)

    def test_failure_and_exception(self):
        def boom():
            raise RuntimeError("x")
        ok, rep = ops_health.run_checks({"a": lambda: {"ok": True}, "b": boom})
        self.assertFalse(ok)
        self.assertFalse(rep["b"]["ok"])

    def test_disabled_skipped(self):
        ok, rep = ops_health.run_checks({"a": lambda: {"enabled": False}})
        self.assertTrue(ok)
        self.assertTrue(rep["a"]["skipped"])


if __name__ == "__main__":
    unittest.main()
