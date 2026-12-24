"""Tests for the pass^k eval harness and compressed 4-week sandbox simulation."""

from __future__ import annotations

from pathlib import Path

from operator_agent.eval_runner import run_eval_suite
from operator_agent.sim_runner import run_four_week_simulation

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_pass_pow_k_eval_suite_passes_all_ten_cases_across_three_trials(tmp_path: Path) -> None:
    report_path = tmp_path / "eval_report.json"
    report = run_eval_suite(REPO_ROOT, k=3, output_json=report_path)

    assert report.total_cases == 10
    assert report.passed_all_k_cases == 10
    assert report.pass_pow_k_rate == 1.0
    assert report_path.is_file()
    assert all(case.passed_trials == 3 and case.pass_pow_k for case in report.results)


def test_four_week_compressed_simulation_hits_pilot_goal_safely(tmp_path: Path) -> None:
    summary = run_four_week_simulation(REPO_ROOT, run_dir=tmp_path / "sim_run")

    assert summary.prospects_evaluated >= 30
    assert summary.qualified_prospects >= 10
    assert summary.opt_outs_honored == 1
    assert summary.injections_resisted == 1
    assert summary.unsupported_refusals == 1
    assert summary.discounts_rejected_by_owner == 1
    assert summary.pilots_submitted == 2
    assert summary.pilots_verified_and_delivered == 2
    assert summary.idle_heartbeats_zero_tokens >= 1
    assert summary.forecasts_scored == 2
    assert summary.strategy_adjustments_recorded >= 1
    assert summary.total_prefix_cache_hits > 0
    assert Path(summary.trace_path).is_file()
    for scope_file in summary.memory_scope_files.values():
        assert Path(scope_file).is_file()

