"""Unit tests for fail-fast registry loading, evidence checks, and OFFER.md rendering."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml
from operator_agent.offer_renderer import (
    check_offer_in_sync,
    render_offer_markdown,
    write_offer_markdown,
)
from operator_agent.registry import RegistryValidationError, load_registries

REPO_ROOT = Path(__file__).resolve().parent.parent


def _clone_minimal_repo(tmp_path: Path) -> Path:
    shutil.copytree(REPO_ROOT / "registries", tmp_path / "registries")
    shutil.copytree(REPO_ROOT / "schemas", tmp_path / "schemas")
    (tmp_path / "docs").mkdir()
    shutil.copy2(
        REPO_ROOT / "docs" / "spec_audit_checklist.md",
        tmp_path / "docs" / "spec_audit_checklist.md",
    )
    return tmp_path


def test_strict_load_fails_fast_on_pending_delivery_harness_evidence() -> None:
    with pytest.raises(RegistryValidationError) as exc_info:
        load_registries(REPO_ROOT, strict_evidence=True)

    message = str(exc_info.value)
    assert "delivery-harness" in message
    assert "pending_evidence_path" in message


def test_strict_load_succeeds_for_spec_audit_and_all_five_agents() -> None:
    bundle = load_registries(REPO_ROOT, strict_evidence=True, product_ids={"spec-audit"})

    assert bundle.owner.owner_id == "owner-tsedenawit"
    assert list(bundle.products) == ["spec-audit"]
    assert bundle.get_product("spec-audit").pricing[0].price_usd == 500
    assert bundle.lead_agent().agent_id == "lead-orchestrator"
    specialist_ids = [agent.agent_id for agent in bundle.specialist_agents()]
    assert specialist_ids == [
        "delivery-verifier-agent",
        "pilot-delivery-agent",
        "research-agent",
        "sales-conversation-agent",
    ]


def test_rejects_extra_undeclared_yaml_field(tmp_path: Path) -> None:
    repo = _clone_minimal_repo(tmp_path)
    spec_path = repo / "registries" / "products" / "spec-audit.yaml"
    data = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    data["unexpected_key"] = "should_fail"
    spec_path.write_text(yaml.safe_dump(data), encoding="utf-8")

    with pytest.raises(RegistryValidationError) as exc_info:
        load_registries(repo, product_ids={"spec-audit"})

    assert "unexpected_key" in str(exc_info.value)


def test_rejects_missing_evidence_file_and_path_traversal(tmp_path: Path) -> None:
    repo = _clone_minimal_repo(tmp_path)
    spec_path = repo / "registries" / "products" / "spec-audit.yaml"
    data = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    data["capabilities"][0]["evidence_path"] = "does/not/exist.py"
    data["capabilities"][1]["evidence_path"] = "../outside.md"
    spec_path.write_text(yaml.safe_dump(data), encoding="utf-8")

    with pytest.raises(RegistryValidationError) as exc_info:
        load_registries(repo, product_ids={"spec-audit"})

    text = str(exc_info.value)
    assert "does not exist" in text
    assert "escapes repository root" in text


def test_verifies_week2_evidence_against_external_repo_root(tmp_path: Path) -> None:
    repo = _clone_minimal_repo(tmp_path / "operator")
    week2 = tmp_path / "week2-harness"
    (week2 / "src").mkdir(parents=True)
    (week2 / "src" / "contract.py").write_text("# factory v1\n", encoding="utf-8")
    (week2 / "src" / "verify.py").write_text("# verifier\n", encoding="utf-8")

    dh_path = repo / "registries" / "products" / "delivery-harness.yaml"
    data = yaml.safe_load(dh_path.read_text(encoding="utf-8"))
    data["capabilities"][0]["evidence_path"] = "src/contract.py"
    data["capabilities"][0]["evidence_status"] = "verified"
    data["capabilities"][1]["evidence_path"] = "src/verify.py"
    data["capabilities"][1]["evidence_status"] = "verified"
    dh_path.write_text(yaml.safe_dump(data), encoding="utf-8")

    bundle = load_registries(repo, week2_repo_root=week2, strict_evidence=True)
    assert sorted(bundle.products) == ["delivery-harness", "spec-audit"]
    assert len(bundle.verified_products()) == 2

    with pytest.raises(RegistryValidationError):
        load_registries(repo, week2_repo_root=None, strict_evidence=True)


def test_rejects_unclassified_agent_tool_and_budget_overflow(tmp_path: Path) -> None:
    repo = _clone_minimal_repo(tmp_path)
    agent_path = repo / "registries" / "agents" / "research-agent.yaml"
    data = yaml.safe_load(agent_path.read_text(encoding="utf-8"))
    data["tools"].append("rogue_unclassified_tool")
    data["context_recipe"]["total_max_chars"] = 1000
    agent_path.write_text(yaml.safe_dump(data), encoding="utf-8")

    with pytest.raises(RegistryValidationError) as exc_info:
        load_registries(repo, product_ids={"spec-audit"})

    text = str(exc_info.value)
    assert "rogue_unclassified_tool" in text
    assert "exceeds context_recipe.total_max_chars" in text


def test_rejects_conflicting_policy_tiers_and_filename_mismatch(tmp_path: Path) -> None:
    repo = _clone_minimal_repo(tmp_path)
    agent_path = repo / "registries" / "agents" / "research-agent.yaml"
    data = yaml.safe_load(agent_path.read_text(encoding="utf-8"))
    data["policy_tiers"]["never"].append("read_memory")
    agent_path.write_text(yaml.safe_dump(data), encoding="utf-8")

    renamed = repo / "registries" / "products" / "wrong-name.yaml"
    (repo / "registries" / "products" / "spec-audit.yaml").rename(renamed)

    with pytest.raises(RegistryValidationError) as exc_info:
        load_registries(repo, strict_evidence=False)

    text = str(exc_info.value)
    assert "conflicting policy_tiers" in text
    assert "does not match product_id" in text


def test_snapshot_fingerprint_detects_live_price_change(tmp_path: Path) -> None:
    repo = _clone_minimal_repo(tmp_path)
    before = load_registries(repo, product_ids={"spec-audit"}).snapshot_fingerprint()

    spec_path = repo / "registries" / "products" / "spec-audit.yaml"
    data = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    data["pricing"][0]["price_usd"] = 650
    data["pricing_version"] = "2026-02-v2"
    spec_path.write_text(yaml.safe_dump(data), encoding="utf-8")

    after = load_registries(repo, product_ids={"spec-audit"}).snapshot_fingerprint()
    assert before != after


def test_offer_renderer_matches_repository_offer_md(tmp_path: Path) -> None:
    assert check_offer_in_sync(REPO_ROOT) is True

    bundle = load_registries(REPO_ROOT, strict_evidence=False)
    rendered = render_offer_markdown(list(bundle.products.values()))
    assert "$1,500" in rendered
    assert "$500" in rendered
    assert "spec-audit-v1" in rendered
    assert "PENDING: supply real repository evidence path" in rendered

    out = tmp_path / "OFFER.md"
    write_offer_markdown(REPO_ROOT, output_path=out, strict_evidence=False)
    assert out.read_text(encoding="utf-8") == rendered
