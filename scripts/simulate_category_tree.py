#!/usr/bin/env python3
"""scripts/simulate_category_tree.py — Dynamic Category Tree & Trend-to-Search Simulator.

Demonstrates:
  1. Synthetic category tree construction (unlimited depth, roles, weights, dual toggles).
  2. Contextual trend routing (Fashion, Running shoes, Adidas running shoes, disabled Adidas, parent-only Footwear, unmatched text).
  3. Fair selection via Smooth Weighted Round-Robin (SWRR) with blank-preserving NULL weights (effective 50).
  4. 75% Priority / 25% Coverage target ratio with fractional accumulation across batches.
  5. Duplicate query merging with strictest discount.
  6. Task state persistence, retries, and simulated process restart recovery.
  7. ZERO live network, Telegram, or affiliate provider access.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from typing import List, Dict, Any

# Ensure workspace root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from analyzer.category_tree import CategoryTree
from analyzer.query_builder import build_queries
from analyzer.search_models import TrendSnapshot, SearchResult
from analyzer.search_scheduler import (
    plan_batch,
    record_result,
    start_task,
)
from analyzer.trend_router import match_trends
from database import db_manager, category_repository
from database.category_repository import recover_interrupted_tasks


def setup_simulation_db() -> str:
    """Create a temporary SQLite database initialized with schema v3."""
    temp_dir = tempfile.mkdtemp()
    db_path = os.path.join(temp_dir, "simulation_category_tree.db")
    db_manager.DB_PATH = db_path
    db_manager.init_db()
    return db_path


def seed_synthetic_tree() -> Dict[str, int]:
    """Build the synthetic reference category tree."""
    ids = {}
    # Root: Fashion (group)
    ids["Fashion"] = category_repository.add_category(
        "Fashion", search_role="group"
    )

    # Footwear (product: shoes, min_discount: 25)
    ids["Footwear"] = category_repository.add_category(
        "Footwear",
        parent_id=ids["Fashion"],
        search_role="product",
        search_text="shoes",
        min_discount=25,
        priority_weight=80,
    )

    # Sandals (product: sandals, priority: NULL -> effective 50)
    ids["Sandals"] = category_repository.add_category(
        "Sandals",
        parent_id=ids["Fashion"],
        search_role="product",
        search_text="sandals",
        min_discount=20,
        priority_weight=None,
    )

    # Shirts (product: shirts, priority: 30)
    ids["Shirts"] = category_repository.add_category(
        "Shirts",
        parent_id=ids["Fashion"],
        search_role="product",
        search_text="shirts",
        min_discount=30,
        priority_weight=30,
    )

    # Sneakers (product: sneakers)
    ids["Sneakers"] = category_repository.add_category(
        "Sneakers",
        parent_id=ids["Footwear"],
        search_role="product",
        search_text="sneakers",
        priority_weight=80,
    )

    # Running (product: running shoes)
    ids["Running"] = category_repository.add_category(
        "Running",
        parent_id=ids["Sneakers"],
        search_role="product",
        search_text="running shoes",
        priority_weight=90,
    )

    # Company (group - contributes no query text)
    ids["Company"] = category_repository.add_category(
        "Company",
        parent_id=ids["Running"],
        search_role="group",
    )

    # Brands under Company
    # Nike (brand: Nike, priority: 80)
    ids["Nike"] = category_repository.add_category(
        "Nike",
        parent_id=ids["Company"],
        search_role="brand",
        search_text="Nike",
        priority_weight=80,
        aliases=["nike kicks", "swoosh"],
    )

    # Adidas (brand: Adidas, priority: NULL -> effective 50)
    ids["Adidas"] = category_repository.add_category(
        "Adidas",
        parent_id=ids["Company"],
        search_role="brand",
        search_text="Adidas",
        priority_weight=None,
        aliases=["three stripes"],
    )

    # Puma (brand: Puma, priority: 20)
    ids["Puma"] = category_repository.add_category(
        "Puma",
        parent_id=ids["Company"],
        search_role="brand",
        search_text="Puma",
        priority_weight=20,
    )

    return ids


def run_trend_routing_demonstrations(ids: Dict[str, int]) -> None:
    """Demonstrate all required trend matching scenarios."""
    print("=" * 80)
    print("1. CONTEXTUAL TREND ROUTING SCENARIOS")
    print("=" * 80)

    test_cases = [
        ("Case 1: Broad Trend 'Fashion'", "Fashion", False, True),
        ("Case 2: Sub-category Trend 'Running shoes'", "Running shoes", False, True),
        ("Case 3: Deep Specific Trend 'Adidas running shoes'", "Adidas running shoes", False, True),
        ("Case 4: Specific Trend with Target Disabled (Adidas Disabled)", "Adidas running shoes", True, True),
        ("Case 5: Parent-only Footwear (Children Traversal Disabled)", "Footwear", False, False),
        ("Case 6: Unmatched External Trend 'Quantum Computing Deals'", "Quantum Computing Deals", False, True),
    ]

    for title, trend_phrase, disable_adidas, enable_footwear_children in test_cases:
        print(f"\n--- {title} ---")
        print(f"Input Trend Phrase: \"{trend_phrase}\"")

        # Configure toggles for test case
        category_repository.set_enabled(ids["Adidas"], not disable_adidas)
        category_repository.set_children_enabled(ids["Footwear"], enable_footwear_children)

        tree = CategoryTree(category_repository.get_all_categories())
        now = time.time()
        snapshot = TrendSnapshot(
            phrases=[trend_phrase],
            source="simulation",
            fetched_at=now,
            expires_at=now + 3600,
            status="live",
        )

        matches = match_trends(snapshot, tree)
        if matches:
            best_match = matches[0]
            target_node = tree.get_node(best_match.target_id)
            res_path = tree.resolve_path(best_match.target_id)
            queries = build_queries(res_path)

            print(f"Matched Node        : {target_node.name if target_node else 'N/A'} (ID: {best_match.target_id})")
            print(f"Matched Path        : {' -> '.join(tree.get_node(nid).name for nid in best_match.path_ids if tree.get_node(nid))}")
            print(f"Matched Phrases     : {best_match.matched_phrases}")
            print(f"Specificity Score   : {best_match.specificity_score}")
            print(f"Is Blocked          : {best_match.is_blocked} {f'({best_match.blocked_reason})' if best_match.is_blocked else ''}")
            if queries:
                print(f"Executable Queries  : {[q.query_text for q in queries]}")
            else:
                print(f"Executable Queries  : None ({res_path.blocked_reason})")
        else:
            print("Matched Node        : None (Unmatched trend)")
            print("Action              : Falls back to ordinary fair weighted rotation, labelled 'rotation'.")

        # Plan a 1-slot search batch to see actual scheduler response
        tasks = plan_batch(tree, snapshot, budget=1, now=now)
        if tasks:
            t = tasks[0]
            print(f"Dispatched Task     : query=\"{t.query}\", reason=\"{t.reason}\", node_id={t.selected_owner_id}")
        else:
            print("Dispatched Task     : No eligible targets available.")

    # Re-enable Adidas and Footwear children for subsequent simulations
    category_repository.set_enabled(ids["Adidas"], True)
    category_repository.set_children_enabled(ids["Footwear"], True)


def run_batch_scheduling_simulation(ids: Dict[str, int], num_batches: int = 8, batch_size: int = 4) -> None:
    """Demonstrate 75/25 ratio, fair SWRR distribution, and coverage across multiple rounds."""
    print("\n" + "=" * 80)
    print("2. MULTI-BATCH SCHEDULING (75% PRIORITY/TREND, 25% COVERAGE)")
    print("=" * 80)

    simulated_now = time.time()
    reason_counts: Dict[str, int] = {}
    query_counts: Dict[str, int] = {}
    total_tasks = 0

    # Alternating simulated trends
    trend_cycle = [
        ["Running shoes"],
        [],  # Ordinary rotation batch
        ["Nike sneakers"],
        [],
        ["Sandals"],
        [],
        ["Shirts"],
        [],
    ]

    for batch_num in range(1, num_batches + 1):
        tree = CategoryTree(category_repository.get_all_categories())
        phrases = trend_cycle[(batch_num - 1) % len(trend_cycle)]
        snapshot = TrendSnapshot(
            phrases=phrases,
            source="simulation",
            fetched_at=simulated_now,
            expires_at=simulated_now + 3600,
            status="live" if phrases else "unavailable",
        )

        tasks = plan_batch(tree, snapshot, budget=batch_size, now=simulated_now)
        print(f"\nBatch #{batch_num:02d} (Input Trends: {phrases or 'None'} | Budget: {batch_size}): Planned {len(tasks)} task(s)")

        for task in tasks:
            total_tasks += 1
            reason_counts[task.reason] = reason_counts.get(task.reason, 0) + 1
            query_counts[task.query] = query_counts.get(task.query, 0) + 1
            print(f"  • Task {task.id[:8]}.. | Query: \"{task.query:<24}\" | Reason: {task.reason:<10} | Node: {task.selected_owner_id}")

            # Record simulated successful scrape
            res = SearchResult(
                status="success",
                pages_attempted=1,
                pages_succeeded=1,
                qualified_count=2,
                enqueued_count=2,
                error_code=None,
            )
            assert start_task(task.id, now=simulated_now)
            record_result(task.id, res, now=simulated_now)

        simulated_now += 300  # advance virtual clock by 5 minutes

    print("\n--- Scheduling Distribution Summary ---")
    print(f"Total Dispatched Tasks: {total_tasks}")
    print("By Allocation Reason:")
    for reason, count in sorted(reason_counts.items()):
        pct = (count / total_tasks * 100) if total_tasks else 0
        print(f"  {reason:<12}: {count:>3} ({pct:5.1f}%)")

    print("\nBy Composed Search Query:")
    for query, count in sorted(query_counts.items(), key=lambda x: -x[1]):
        print(f"  \"{query}\": {count} time(s)")


def run_failure_retry_and_restart_simulation(ids: Dict[str, int]) -> None:
    """Demonstrate failure reporting, 5m/15m/60m retries, and simulated restart recovery."""
    print("\n" + "=" * 80)
    print("3. FAILURE RETRIES (5m, 15m, 60m) & RESTART RECOVERY")
    print("=" * 80)

    sim_time = time.time()
    tree = CategoryTree(category_repository.get_all_categories())
    snapshot = TrendSnapshot(phrases=[], source="sim", fetched_at=sim_time, expires_at=sim_time + 3600, status="live")

    # Dispatch 1 task
    tasks = plan_batch(tree, snapshot, budget=1, now=sim_time)
    assert len(tasks) == 1
    task = tasks[0]
    print(f"Dispatched Task: {task.id[:8]}.. for query \"{task.query}\"")

    # Simulate Scraper Failure (e.g. Blocked page)
    fail_res = SearchResult(
        status="failed",
        pages_attempted=1,
        pages_succeeded=0,
        qualified_count=0,
        enqueued_count=0,
        error_code="page_blocked",
    )
    assert start_task(task.id, now=sim_time)
    record_result(task.id, fail_res, now=sim_time)
    print("Result Recorded : status='failed', error='page_blocked'")

    # Inspect Task in DB
    stored = category_repository.get_search_task(task.id)
    assert stored is not None
    assert stored.attempt_count == 1
    assert stored.next_attempt_at == sim_time + 300
    print(f"Task State in DB: state='{stored.state}', attempt_count={stored.attempt_count}, next_retry_at={time.ctime(stored.next_attempt_at)}")
    delay_minutes = (stored.next_attempt_at - sim_time) / 60
    print(f"Retry Delay     : {delay_minutes:.1f} minutes (matches 5-minute initial backoff)")

    # Simulate Process Crash / Restart Recovery
    print("\nSimulating unexpected worker crash with task in 'executing' state...")
    from analyzer.search_models import SearchTask
    import uuid
    # Seed an orphaned executing task
    orphan = SearchTask(
        id=str(uuid.uuid4()),
        query="Orphaned Search",
        normalized_query="orphaned search",
        contributor_ids=[ids["Nike"]],
        selected_owner_id=ids["Nike"],
        reason="priority",
        tree_revision=category_repository.get_tree_revision(),
        state="executing",
        created_at=sim_time,
    )
    category_repository.create_search_task(orphan)
    print(f"Created in-flight task {orphan.id[:8]}.. in 'executing' state.")

    # Run startup recovery
    recovered = recover_interrupted_tasks(now=sim_time + 10)
    print(f"Restart Recovery: {recovered} interrupted task(s) recovered to 'pending' state with retry scheduled.")
    orphan_after = category_repository.get_search_task(orphan.id)
    assert orphan_after is not None
    print(f"Orphan Task State: state='{orphan_after.state}' (ready for safe rescheduling)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Category Tree & Trend-to-Search Simulator")
    parser.add_argument("--batches", type=int, default=8, help="Number of simulation batches (default: 8)")
    parser.add_argument("--batch-size", type=int, default=4, help="Batch search budget per round (default: 4)")
    args = parser.parse_args()

    print("Deal Hunter — Dynamic Category Tree & Trend-to-Search Simulation")
    print("Isolated synthetic SQLite environment initializing...")
    db_path = setup_simulation_db()
    print(f"Synthetic DB Created: {db_path}")

    ids = seed_synthetic_tree()
    print(f"Seeded {len(ids)} categories in synthetic tree.")

    run_trend_routing_demonstrations(ids)
    run_batch_scheduling_simulation(ids, num_batches=args.batches, batch_size=args.batch_size)
    run_failure_retry_and_restart_simulation(ids)

    print("\n" + "=" * 80)
    print("OFFLINE SIMULATION COMPLETED (not live search or delivery verification)")
    print("=" * 80)


if __name__ == "__main__":
    main()
