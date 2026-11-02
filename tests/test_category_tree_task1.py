"""Tests for Task 1: Schema migration v3, Category Repository, revision management, constraints and legacy adapters."""

import sqlite3
import pytest
from pathlib import Path

from analyzer.search_models import CategoryRecord, QueryVariant
from database import category_repository, db_manager, migrations
from database.category_repository import CategoryValidationError, StaleRevisionError


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    """Provide an isolated, migrated database for repository tests."""
    db_file = tmp_path / "test_repo.db"
    monkeypatch.setattr(db_manager, "DB_PATH", str(db_file))
    migrations.run_migrations(db_file)
    return db_file


class TestSchemaMigrationV3:
    def test_migration_fresh_database(self, tmp_path):
        """A non-existent database initializes cleanly to schema version 3 with all tables."""
        db_file = tmp_path / "fresh.db"
        version = migrations.run_migrations(db_file)
        assert version == migrations.CURRENT_SCHEMA_VERSION
        assert migrations.get_schema_version(db_file) == migrations.CURRENT_SCHEMA_VERSION

        conn = sqlite3.connect(str(db_file))
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row[0] for row in cur.fetchall()}
        conn.close()

        required = {
            "schema_version", "categories", "category_query_variants",
            "category_sibling_state", "category_attempt_state",
            "search_tasks", "tree_metadata", "settings", "channels"
        }
        assert required.issubset(tables)

    def test_migration_populated_v2_to_v3(self, tmp_path):
        """Populated v2 database upgrades to v3, preserving IDs, keywords, and priority mappings."""
        db_file = tmp_path / "legacy.db"
        conn = sqlite3.connect(str(db_file))
        # Run v1 and v2 migrations explicitly
        migrations._migrate_v1_baseline(conn)
        migrations._migrate_v2_durable_outbox(conn)
        conn.commit()

        # Insert legacy categories with IDs 1, 2, 3
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO categories (id, name, keywords, min_discount, priority, post_format)
            VALUES (1, 'Fashion', 'shoes, sneakers, shoes', 30, 'HIGH', 'hot_deal')
        """)
        cur.execute("""
            INSERT INTO categories (id, name, keywords, min_discount, priority, post_format)
            VALUES (2, 'Electronics', 'laptop, mouse', 15, 'MEDIUM', 'mega_loot')
        """)
        cur.execute("""
            INSERT INTO categories (id, name, keywords, min_discount, priority, post_format)
            VALUES (3, 'Books', 'fiction', 40, 'LOW', 'default')
        """)
        conn.commit()
        conn.close()

        # Run migration to v3
        ver = migrations.run_migrations(db_file)
        assert ver == migrations.CURRENT_SCHEMA_VERSION

        # Verify data preservation
        conn = sqlite3.connect(str(db_file))
        cur = conn.cursor()

        # 1. Fashion
        cur.execute("""
            SELECT id, name, priority_weight, quality_priority_weight, query_mode, post_format_mode, parent_id
            FROM categories WHERE id = 1
        """)
        f_row = cur.fetchone()
        assert f_row[0] == 1
        assert f_row[1] == 'Fashion'
        assert f_row[2] == 80          # HIGH -> 80
        assert f_row[3] == 4           # HIGH quality -> 4
        assert f_row[4] == 'exact'     # legacy categories become roots in exact mode
        assert f_row[5] == 'explicit'  # hot_deal is explicit
        assert f_row[6] is None        # root

        # Variants for Fashion (duplicates trimmed & normalized)
        cur.execute("SELECT query_text FROM category_query_variants WHERE category_id = 1 ORDER BY id")
        f_vars = [r[0] for r in cur.fetchall()]
        assert f_vars == ['shoes', 'sneakers']

        # 2. Electronics
        cur.execute("""
            SELECT id, priority_weight, quality_priority_weight, query_mode, post_format_mode
            FROM categories WHERE id = 2
        """)
        e_row = cur.fetchone()
        assert e_row[0] == 2
        assert e_row[1] == 40          # MEDIUM -> 40
        assert e_row[2] == 2           # MEDIUM quality -> 2
        assert e_row[3] == 'exact'
        assert e_row[4] == 'explicit'

        # 3. Books
        cur.execute("""
            SELECT id, priority_weight, quality_priority_weight, query_mode, post_format_mode
            FROM categories WHERE id = 3
        """)
        b_row = cur.fetchone()
        assert b_row[0] == 3
        assert b_row[1] == 20          # LOW -> 20
        assert b_row[2] == 1           # LOW quality -> 1
        assert b_row[3] == 'exact'
        assert b_row[4] == 'default'

        conn.close()

    def test_migration_running_twice_is_idempotent(self, tmp_path):
        """Running migrations repeatedly does not duplicate rows or fail."""
        db_file = tmp_path / "idempotent.db"
        ver1 = migrations.run_migrations(db_file)
        ver2 = migrations.run_migrations(db_file)
        assert ver1 == migrations.CURRENT_SCHEMA_VERSION
        assert ver2 == migrations.CURRENT_SCHEMA_VERSION

    def test_migration_transaction_rollback_on_failure(self, tmp_path, monkeypatch):
        """Failure midway rolls back atomic transaction without partial schema corruption."""
        db_file = tmp_path / "rollback.db"
        conn = sqlite3.connect(str(db_file))
        migrations._migrate_v1_baseline(conn)
        migrations._migrate_v2_durable_outbox(conn)
        conn.commit()
        conn.close()

        def faulty_migrate_v3(c):
            # Do partial work then raise
            c.execute("ALTER TABLE categories ADD COLUMN dummy_failed_col TEXT")
            raise RuntimeError("Simulated mid-migration failure")

        monkeypatch.setattr(migrations, "_migrate_v3_category_tree", faulty_migrate_v3)

        with pytest.raises(RuntimeError, match="Simulated mid-migration failure"):
            migrations.run_migrations(db_file)

        # Version must still be 2, and dummy_failed_col should not exist
        assert migrations.get_schema_version(db_file) == 2
        conn = sqlite3.connect(str(db_file))
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(categories)")
        cols = {r[1] for r in cur.fetchall()}
        conn.close()
        assert "dummy_failed_col" not in cols


class TestCategoryRepositoryConstraints:
    def test_null_priority_survives_repeated_app_initialization(self, isolated_db, monkeypatch):
        """Unset priority is stored as genuinely NULL and survives repeated init_db calls."""
        cat_id = category_repository.add_category(
            name="BlankPriorityNode",
            parent_id=None,
            priority_weight=None,  # blank
            search_role="product",
            search_text="shoes",
        )

        cat = category_repository.get_category(cat_id)
        assert cat.priority_weight is None
        assert cat.effective_priority_weight == 50  # effective is 50

        # Repeated init_db calls must NOT overwrite NULL priority_weight
        db_manager.init_db()
        db_manager.init_db()

        cat_after = category_repository.get_category(cat_id)
        assert cat_after.priority_weight is None
        assert cat_after.effective_priority_weight == 50

        # Check raw database value
        conn = sqlite3.connect(str(isolated_db))
        cur = conn.cursor()
        cur.execute("SELECT priority_weight FROM categories WHERE id = ?", (cat_id,))
        raw_val = cur.fetchone()[0]
        conn.close()
        assert raw_val is None

    def test_priority_weight_range_validation(self, isolated_db):
        """Priority weight must be None or between 1 and 100."""
        with pytest.raises(CategoryValidationError):
            category_repository.add_category("InvalidLow", priority_weight=0)

        with pytest.raises(CategoryValidationError):
            category_repository.add_category("InvalidHigh", priority_weight=101)

        # Valid boundaries
        id_1 = category_repository.add_category("MinValid", priority_weight=1)
        id_100 = category_repository.add_category("MaxValid", priority_weight=100)
        assert category_repository.get_category(id_1).priority_weight == 1
        assert category_repository.get_category(id_100).priority_weight == 100

    def test_cycle_and_self_parent_rejection(self, isolated_db):
        """Cycles, self-parenting, and non-existent parents must be strictly rejected."""
        root_id = category_repository.add_category("Root")
        child_id = category_repository.add_category("Child", parent_id=root_id)
        grandchild_id = category_repository.add_category("Grandchild", parent_id=child_id)

        # 1. Missing parent
        with pytest.raises(CategoryValidationError, match="does not exist"):
            category_repository.add_category("Ghost", parent_id=99999)

        # 2. Self-parenting
        with pytest.raises(CategoryValidationError, match="cannot be its own parent"):
            category_repository.move_category(root_id, root_id)

        # 3. Cycle: Root -> Child -> Grandchild -> attempt Root parent to Grandchild
        with pytest.raises(CategoryValidationError, match="Cycle detected"):
            category_repository.move_category(root_id, grandchild_id)

    def test_stale_edits_conflict_rejection(self, isolated_db):
        """Edits with an outdated expected_revision return a conflict instead of silently overwriting."""
        rev1 = category_repository.get_tree_revision()
        cat_id = category_repository.add_category("Node", expected_revision=rev1)

        rev2 = category_repository.get_tree_revision()
        assert rev2 > rev1

        # Attempting edit with stale revision rev1 must fail
        with pytest.raises(StaleRevisionError):
            category_repository.update_category(cat_id, name="New Name", expected_revision=rev1)

        # Edit with current rev2 succeeds
        assert category_repository.update_category(cat_id, name="Updated Name", expected_revision=rev2)
        assert category_repository.get_category(cat_id).name == "Updated Name"

    def test_subtree_deletion(self, isolated_db):
        """Deleting a node with delete_subtree=True removes all descendants iteratively."""
        a = category_repository.add_category("A")
        b = category_repository.add_category("B", parent_id=a)
        c = category_repository.add_category("C", parent_id=b)

        # Add variants
        category_repository.add_query_variant(c, "c query")

        # Delete A
        assert category_repository.delete_category(a, delete_subtree=True)

        assert category_repository.get_category(a) is None
        assert category_repository.get_category(b) is None
        assert category_repository.get_category(c) is None

    def test_legacy_adapters(self, isolated_db):
        """Legacy db_manager methods work through category_repository without conflicting storage."""
        # add_category
        cat_id = db_manager.add_category("Shoes", "running, sneakers", 40, priority="HIGH", post_format="hot_deal")
        assert cat_id > 0

        # get_all_categories (returns 6-tuple matching legacy format)
        all_cats = db_manager.get_all_categories()
        matching = [c for c in all_cats if c[0] == cat_id]
        assert len(matching) == 1
        cat = matching[0]
        assert cat[1] == "Shoes"
        assert "running" in cat[2]
        assert cat[3] == 40
        assert cat[4] == "HIGH"
        assert cat[5] == "hot_deal"

        # update_category
        db_manager.update_category(cat_id, "Updated Shoes", "walking", 50, priority="LOW", post_format="mega_loot")
        updated = [c for c in db_manager.get_all_categories() if c[0] == cat_id][0]
        assert updated[1] == "Updated Shoes"
        assert updated[2] == "walking"
        assert updated[3] == 50
        assert updated[4] == "LOW"
        assert updated[5] == "mega_loot"

        # delete_category
        db_manager.delete_category(cat_id)
        assert len([c for c in db_manager.get_all_categories() if c[0] == cat_id]) == 0
