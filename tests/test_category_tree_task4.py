"""Tests for Task 4: Search scheduler, smooth weighted round-robin, coverage reservation, duplicate query merging, and retries."""

import pytest
from pathlib import Path

from analyzer.category_tree import CategoryTree
from analyzer.search_models import CategoryRecord, SearchResult, TrendSnapshot
from analyzer.search_scheduler import (
    get_coverage_fraction_accum,
    plan_batch,
    record_result,
    select_sibling_swrr,
    set_coverage_fraction_accum,
    start_task,
)
from database import category_repository, db_manager, migrations


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    """Provide an isolated migrated database."""
    db_file = tmp_path / "test_scheduler.db"
    monkeypatch.setattr(db_manager, "DB_PATH", str(db_file))
    migrations.run_migrations(db_file)
    return db_file


class TestSmoothWeightedRoundRobin:
    def test_three_equal_siblings_each_selected_once_per_block(self):
        """Three equal siblings (e.g. effective weight 50) each select exactly once in each block of 3."""
        siblings = [
            CategoryRecord(id=1, name="A", priority_weight=50),
            CategoryRecord(id=2, name="B", priority_weight=50),
            CategoryRecord(id=3, name="C", priority_weight=50),
        ]
        states = {}

        # Run 3 blocks of 3 selections (9 selections total)
        for block in range(3):
            block_selected = []
            for _ in range(3):
                chosen, states = select_sibling_swrr(siblings, states)
                block_selected.append(chosen.id)
            # In each block of 3, every sibling must be selected exactly once
            assert sorted(block_selected) == [1, 2, 3]

    def test_fixed_80_50_20_weights_produce_exact_distribution(self):
        """For fixed 80/50/20 weights (sum=150), 150 unconstrained selections produce exactly 80, 50, 20 selections."""
        siblings = [
            CategoryRecord(id=1, name="High", priority_weight=80),
            CategoryRecord(id=2, name="Med", priority_weight=50),
            CategoryRecord(id=3, name="Low", priority_weight=20),
        ]
        states = {}
        counts = {1: 0, 2: 0, 3: 0}

        for _ in range(150):
            chosen, states = select_sibling_swrr(siblings, states)
            counts[chosen.id] += 1

        assert counts[1] == 80
        assert counts[2] == 50
        assert counts[3] == 20


class TestBatchPlanningAndCoverage:
    def test_batch_size_1_reserves_coverage_across_four_opportunities(self, isolated_db):
        """With batch size 1 (25% coverage target), coverage is reserved exactly once every 4 batches."""
        # Tree with 2 roots
        r1 = category_repository.add_category("Root1", search_role="product", search_text="shoes", priority_weight=80)
        r2 = category_repository.add_category("Root2", search_role="product", search_text="shirts", priority_weight=20)
        tree = CategoryTree(category_repository.get_all_categories())

        trends = TrendSnapshot(phrases=[], source="test", fetched_at=1000.0, expires_at=2000.0, status="live")

        # Run 4 batches of budget=1
        reasons = []
        for i in range(4):
            now = 1000.0 + i * 10
            tasks = plan_batch(tree, trends, budget=1, now=now)
            assert len(tasks) == 1
            reasons.append(tasks[0].reason)
            assert start_task(tasks[0].id, now=now)
            record_result(tasks[0].id, SearchResult(status="success"), now=now)

        # In 4 opportunities with 0.25 increment: 0.25, 0.50, 0.75, 1.00 -> 3 priority, 1 coverage
        assert reasons.count("coverage") == 1
        assert reasons.count("priority") == 3

    def test_low_priority_endpoints_receive_coverage(self, isolated_db):
        """Least-recently attempted low-priority endpoint receives reserved coverage."""
        high_id = category_repository.add_category("HighPrio", search_role="product", search_text="laptops", priority_weight=90)
        low_id = category_repository.add_category("LowPrio", search_role="product", search_text="cables", priority_weight=10)

        # A real high-priority dispatch updates per-target coverage history.
        initial = plan_batch(category_repository.get_category_tree(), None, 1, now=5000.0)[0]
        assert initial.selected_owner_id == high_id
        assert start_task(initial.id, now=5000.0)
        record_result(initial.id, SearchResult(status="success"), now=5001.0)

        tree = CategoryTree(category_repository.get_all_categories())
        trends = TrendSnapshot(phrases=[], source="test", fetched_at=6000.0, expires_at=7000.0, status="live")

        # Set coverage accumulator so next batch reserves coverage
        set_coverage_fraction_accum(1.0, now=6000.0)

        tasks = plan_batch(tree, trends, budget=1, now=6000.0)
        assert len(tasks) == 1
        assert tasks[0].reason == "coverage"
        # LowPrio was least-recently attempted (never attempted = 0.0)
        assert tasks[0].selected_owner_id == low_id

    def test_duplicate_query_merging(self, isolated_db):
        """Multiple paths producing identical normalized queries are coalesced into a single physical task with merged contributors and strictest discount."""
        # Cat 1: min_discount 30
        c1 = category_repository.add_category("RunningShoes1", search_role="product", search_text="running shoes", min_discount=30)
        # Cat 2: min_discount 50, produces identical query
        c2 = category_repository.add_category("RunningShoes2", search_role="product", search_text="RUNNING   shoes", min_discount=50)

        tree = CategoryTree(category_repository.get_all_categories())
        trends = TrendSnapshot(phrases=[], source="test", fetched_at=1000.0, expires_at=2000.0, status="live")

        tasks = plan_batch(tree, trends, budget=2, now=1000.0)
        # Since both normalize to 'running shoes', only 1 task must be returned
        assert len(tasks) == 1
        t = tasks[0]
        assert t.normalized_query == "running shoes"
        assert set(t.contributor_ids) == {c1, c2}

    def test_preview_mode_does_not_mutate_state(self, isolated_db):
        """plan_batch with preview=True does not persist tasks, update credits, or advance accumulator."""
        category_repository.add_category("PreviewNode", search_role="product", search_text="headphones")
        tree = CategoryTree(category_repository.get_all_categories())
        trends = TrendSnapshot(phrases=[], source="test", fetched_at=1000.0, expires_at=2000.0, status="live")

        # Record initial state
        initial_accum = get_coverage_fraction_accum()

        tasks = plan_batch(tree, trends, budget=2, now=1000.0, preview=True)
        assert len(tasks) >= 1

        # Check DB: no search_tasks should be stored
        tasks_in_db = category_repository.get_due_search_tasks(now=2000.0)
        assert len(tasks_in_db) == 0

        # Accumulator must be unchanged
        assert get_coverage_fraction_accum() == initial_accum


class TestRetriesAndDurableTasks:
    def test_retries_delayed_at_5_15_60_minutes_then_cooldown(self, isolated_db):
        """Failed search is retried with 5m, 15m, 60m delays using injected clock, then enters 6h cooldown."""
        cid = category_repository.add_category("FailNode", search_role="product", search_text="test item")
        tree = CategoryTree(category_repository.get_all_categories())
        trends = TrendSnapshot(phrases=[], source="test", fetched_at=1000.0, expires_at=2000.0, status="live")

        tasks = plan_batch(tree, trends, budget=1, now=1000.0)
        task_id = tasks[0].id

        # 1. Failure at t = 1000.0 -> retry 1 scheduled at 1000 + 300 (5m) = 1300
        assert start_task(task_id, now=1000.0)
        record_result(task_id, SearchResult(status="failed", error_code="timeout"), now=1000.0)
        t1 = category_repository.get_search_task(task_id)
        assert t1.state == "retry_wait"
        assert t1.attempt_count == 1
        assert t1.next_attempt_at == 1000.0 + 300.0

        # 2. Failure at t = 1300.0 -> retry 2 scheduled at 1300 + 900 (15m) = 2200
        assert plan_batch(tree, trends, 1, now=1300.0)[0].id == task_id
        assert start_task(task_id, now=1300.0)
        record_result(task_id, SearchResult(status="failed", error_code="blocked"), now=1300.0)
        t2 = category_repository.get_search_task(task_id)
        assert t2.state == "retry_wait"
        assert t2.attempt_count == 2
        assert t2.next_attempt_at == 1300.0 + 900.0

        # 3. Failure at t = 2200.0 -> retry 3 scheduled at 2200 + 3600 (60m) = 5800
        assert plan_batch(tree, trends, 1, now=2200.0)[0].id == task_id
        assert start_task(task_id, now=2200.0)
        record_result(task_id, SearchResult(status="failed", error_code="captcha"), now=2200.0)
        t3 = category_repository.get_search_task(task_id)
        assert t3.state == "retry_wait"
        assert t3.attempt_count == 3
        assert t3.next_attempt_at == 2200.0 + 3600.0

        # 4. Failure at t = 5800.0 -> exceeds retries -> task marked failed and node enters 6h cooldown
        assert plan_batch(tree, trends, 1, now=5800.0)[0].id == task_id
        assert start_task(task_id, now=5800.0)
        record_result(task_id, SearchResult(status="failed", error_code="fatal"), now=5800.0)
        t4 = category_repository.get_search_task(task_id)
        assert t4.state == "failed"
        assert t4.attempt_count == 4

        # Verify category attempt state reflects 6-hour cooldown
        att = category_repository.get_attempt_state(cid)
        assert att["consecutive_failures"] >= 3
        assert att["cooldown_until"] >= 5800.0 + 6 * 3600.0

    def test_crash_recovery_resets_in_progress_tasks(self, isolated_db):
        """Interrupted in-progress tasks are reset to pending on restart."""
        cid = category_repository.add_category("Item", search_role="product", search_text="item")
        tree = CategoryTree(category_repository.get_all_categories())
        trends = TrendSnapshot(phrases=[], source="test", fetched_at=1000.0, expires_at=2000.0, status="live")

        tasks = plan_batch(tree, trends, budget=1, now=1000.0)
        task_id = tasks[0].id

        # Mark in progress
        category_repository.update_search_task_state(task_id, state="in_progress")
        assert category_repository.get_search_task(task_id).state == "in_progress"

        # Simulate bot restart recovery
        recovered = category_repository.recover_interrupted_tasks(now=1050.0)
        assert recovered == 1
        t_recovered = category_repository.get_search_task(task_id)
        assert t_recovered.state == "pending"
