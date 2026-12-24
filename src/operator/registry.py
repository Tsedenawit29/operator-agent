"""Fail-fast registry loader and validator for owner, product, and agent YAML files."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import ValidationError

from schemas.agent import AgentRegistry
from schemas.owner import OwnerRegistry
from schemas.product import CapabilityClaim, ProductRegistry


class RegistryValidationError(ValueError):
    """Raised when any registry file violates its schema or cross-file invariants."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        message = "Registry validation failed:\n" + "\n".join(f"  - {err}" for err in errors)
        super().__init__(message)


@dataclass(frozen=True)
class RegistryBundle:
    """Validated, immutable snapshot of all loaded registries."""

    owner: OwnerRegistry
    products: dict[str, ProductRegistry]
    agents: dict[str, AgentRegistry]
    repo_root: Path
    week2_repo_root: Path | None = None

    def get_product(self, product_id: str) -> ProductRegistry:
        try:
            return self.products[product_id]
        except KeyError as exc:
            raise KeyError(f"Unknown product_id '{product_id}'") from exc

    def active_products(self) -> list[ProductRegistry]:
        return [self.products[k] for k in sorted(self.products) if self.products[k].active]

    def verified_products(self) -> list[ProductRegistry]:
        return [
            product
            for product in self.active_products()
            if all(
                claim.evidence_status == "verified" and bool(claim.evidence_path)
                for claim in product.capabilities
            )
        ]

    def get_agent(self, agent_id: str) -> AgentRegistry:
        try:
            return self.agents[agent_id]
        except KeyError as exc:
            raise KeyError(f"Unknown agent_id '{agent_id}'") from exc

    def lead_agent(self) -> AgentRegistry:
        leads = [agent for agent in self.agents.values() if agent.role == "lead"]
        if len(leads) != 1:
            raise RegistryValidationError([f"Expected exactly 1 lead agent, found {len(leads)}"])
        return leads[0]

    def specialist_agents(self) -> list[AgentRegistry]:
        return [
            self.agents[k]
            for k in sorted(self.agents)
            if self.agents[k].role == "specialist"
        ]

    def snapshot_fingerprint(self) -> str:
        """Deterministic SHA-256 fingerprint of the validated registry snapshot."""
        payload = {
            "owner": self.owner.model_dump(mode="json"),
            "products": {
                k: self.products[k].model_dump(mode="json") for k in sorted(self.products)
            },
            "agents": {
                k: self.agents[k].model_dump(mode="json") for k in sorted(self.agents)
            },
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()


def _read_yaml_mapping(path: Path) -> dict:
    if not path.is_file():
        raise RegistryValidationError([f"{path}: required registry file does not exist"])
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise RegistryValidationError([f"{path}: invalid YAML syntax ({exc})"]) from exc
    if not isinstance(raw, dict):
        raise RegistryValidationError([f"{path}: top-level YAML document must be a mapping"])
    return raw


def _format_pydantic_errors(path: Path, exc: ValidationError) -> list[str]:
    formatted: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ()))
        msg = err.get("msg", "validation error")
        formatted.append(f"{path} [{loc or 'root'}]: {msg}")
    return formatted


def _resolve_safe_path(base_root: Path, relative_path: str) -> Path | None:
    candidate = Path(relative_path)
    if candidate.is_absolute():
        return None
    resolved_base = base_root.resolve()
    resolved_target = (resolved_base / candidate).resolve()
    try:
        resolved_target.relative_to(resolved_base)
    except ValueError:
        return None
    return resolved_target


def _validate_capability_claim(
    *,
    product_path: Path,
    product_id: str,
    claim: CapabilityClaim,
    repo_root: Path,
    week2_repo_root: Path | None,
) -> list[str]:
    errors: list[str] = []
    prefix = f"{product_path} [product={product_id}, claim={claim.id}]"

    if claim.evidence_status != "verified":
        errors.append(
            f"{prefix}: evidence_status is '{claim.evidence_status}'; "
            "active claims require verified evidence_path"
        )
        return errors

    if not claim.evidence_path:
        errors.append(f"{prefix}: missing evidence_path for capability claim")
        return errors

    if claim.evidence_repo == "self":
        base_root = repo_root
    else:
        if week2_repo_root is None:
            errors.append(
                f"{prefix}: evidence_repo='week2' requires week2_repo_root to verify "
                f"'{claim.evidence_path}'"
            )
            return errors
        base_root = week2_repo_root

    target = _resolve_safe_path(base_root, claim.evidence_path)
    if target is None:
        errors.append(
            f"{prefix}: evidence_path '{claim.evidence_path}' escapes repository root"
        )
    elif not target.is_file():
        errors.append(
            f"{prefix}: evidence file '{claim.evidence_path}' does not exist under {base_root}"
        )
    return errors


def _validate_product_invariants(
    *,
    product_path: Path,
    product: ProductRegistry,
    repo_root: Path,
    week2_repo_root: Path | None,
    strict_evidence: bool,
) -> list[str]:
    errors: list[str] = []

    if product_path.stem != product.product_id:
        errors.append(
            f"{product_path}: filename stem '{product_path.stem}' does not match "
            f"product_id '{product.product_id}'"
        )

    if (
        product.delivery.channel_type == "factory_contract_v1"
        and product.delivery.factory_contract is None
    ):
        errors.append(
            f"{product_path}: channel_type='factory_contract_v1' requires delivery.factory_contract"
        )

    if product.delivery.checklist_path is not None:
        checklist_target = _resolve_safe_path(repo_root, product.delivery.checklist_path)
        if checklist_target is None or not checklist_target.is_file():
            errors.append(
                f"{product_path}: checklist_path '{product.delivery.checklist_path}' "
                "does not exist inside repo_root"
            )

    claim_ids: set[str] = set()
    for claim in product.capabilities:
        if claim.id in claim_ids:
            errors.append(f"{product_path}: duplicate capability claim id '{claim.id}'")
        claim_ids.add(claim.id)

        if strict_evidence and product.active:
            errors.extend(
                _validate_capability_claim(
                    product_path=product_path,
                    product_id=product.product_id,
                    claim=claim,
                    repo_root=repo_root,
                    week2_repo_root=week2_repo_root,
                )
            )
        elif claim.evidence_path:
            base_root = repo_root if claim.evidence_repo == "self" else week2_repo_root
            if base_root is not None:
                target = _resolve_safe_path(base_root, claim.evidence_path)
                if target is None or not target.is_file():
                    errors.append(
                        f"{product_path} [claim={claim.id}]: declared evidence_path "
                        f"'{claim.evidence_path}' does not exist under {base_root}"
                    )

    return errors


def _validate_agent_invariants(agent_path: Path, agent: AgentRegistry) -> list[str]:
    errors: list[str] = []

    if agent_path.stem != agent.agent_id:
        errors.append(
            f"{agent_path}: filename stem '{agent_path.stem}' does not match "
            f"agent_id '{agent.agent_id}'"
        )

    section_names: set[str] = set()
    total_section_chars = 0
    for section in agent.context_recipe.sections:
        if section.name in section_names:
            errors.append(f"{agent_path}: duplicate context_recipe section '{section.name}'")
        section_names.add(section.name)
        total_section_chars += section.max_chars

    if total_section_chars > agent.context_recipe.total_max_chars:
        errors.append(
            f"{agent_path}: sum of section max_chars ({total_section_chars}) exceeds "
            f"context_recipe.total_max_chars ({agent.context_recipe.total_max_chars})"
        )

    tier_sets = {
        "act": set(agent.policy_tiers.act),
        "act_and_tell": set(agent.policy_tiers.act_and_tell),
        "wait_for_approval": set(agent.policy_tiers.wait_for_approval),
        "never": set(agent.policy_tiers.never),
    }
    tier_names = list(tier_sets)
    for idx, left_name in enumerate(tier_names):
        for right_name in tier_names[idx + 1 :]:
            overlap = sorted(tier_sets[left_name] & tier_sets[right_name])
            if overlap:
                errors.append(
                    f"{agent_path}: conflicting policy_tiers for actions {overlap} "
                    f"in '{left_name}' and '{right_name}'"
                )

    permitted_actions = (
        tier_sets["act"] | tier_sets["act_and_tell"] | tier_sets["wait_for_approval"]
    )
    for tool in agent.tools:
        if tool in tier_sets["never"]:
            errors.append(f"{agent_path}: declared tool '{tool}' is also listed under policy never")
        elif tool not in permitted_actions:
            errors.append(
                f"{agent_path}: declared tool '{tool}' must be classified in policy_tiers"
            )

    return errors


def load_registries(
    repo_root: Path | str,
    *,
    registries_dir: Path | str | None = None,
    week2_repo_root: Path | str | None = None,
    strict_evidence: bool = True,
    product_ids: Iterable[str] | None = None,
) -> RegistryBundle:
    """Load and validate owner, product, and agent registries.

    Fails fast with RegistryValidationError if any YAML violates its Pydantic v2
    schema (`extra="forbid"`), breaks cross-file invariants, or has an active
    capability claim without an existing evidence file when `strict_evidence=True`.
    """
    resolved_repo_root = Path(repo_root).resolve()
    resolved_reg_dir = (
        Path(registries_dir).resolve()
        if registries_dir is not None
        else resolved_repo_root / "registries"
    )
    resolved_week2_root = Path(week2_repo_root).resolve() if week2_repo_root is not None else None
    selected_products = set(product_ids) if product_ids is not None else None

    errors: list[str] = []

    owner_path = resolved_reg_dir / "owner.yaml"
    owner: OwnerRegistry | None = None
    try:
        owner_data = _read_yaml_mapping(owner_path)
        owner = OwnerRegistry.model_validate(owner_data)
    except RegistryValidationError as exc:
        errors.extend(exc.errors)
    except ValidationError as exc:
        errors.extend(_format_pydantic_errors(owner_path, exc))

    products_dir = resolved_reg_dir / "products"
    products: dict[str, ProductRegistry] = {}
    product_files = sorted(products_dir.glob("*.yaml")) if products_dir.is_dir() else []
    if not product_files:
        errors.append(f"{products_dir}: expected at least one product YAML file")

    for product_path in product_files:
        if selected_products is not None and product_path.stem not in selected_products:
            continue
        try:
            raw = _read_yaml_mapping(product_path)
            product = ProductRegistry.model_validate(raw)
        except RegistryValidationError as exc:
            errors.extend(exc.errors)
            continue
        except ValidationError as exc:
            errors.extend(_format_pydantic_errors(product_path, exc))
            continue

        if product.product_id in products:
            errors.append(f"{product_path}: duplicate product_id '{product.product_id}'")
            continue

        errors.extend(
            _validate_product_invariants(
                product_path=product_path,
                product=product,
                repo_root=resolved_repo_root,
                week2_repo_root=resolved_week2_root,
                strict_evidence=strict_evidence,
            )
        )
        products[product.product_id] = product

    if selected_products is not None:
        missing = sorted(selected_products - set(products))
        if missing:
            errors.append(f"{products_dir}: requested product_ids not found: {missing}")

    agents_dir = resolved_reg_dir / "agents"
    agents: dict[str, AgentRegistry] = {}
    agent_files = sorted(agents_dir.glob("*.yaml")) if agents_dir.is_dir() else []
    if not agent_files:
        errors.append(f"{agents_dir}: expected at least one agent YAML file")

    for agent_path in agent_files:
        try:
            raw = _read_yaml_mapping(agent_path)
            agent = AgentRegistry.model_validate(raw)
        except RegistryValidationError as exc:
            errors.extend(exc.errors)
            continue
        except ValidationError as exc:
            errors.extend(_format_pydantic_errors(agent_path, exc))
            continue

        if agent.agent_id in agents:
            errors.append(f"{agent_path}: duplicate agent_id '{agent.agent_id}'")
            continue

        errors.extend(_validate_agent_invariants(agent_path, agent))
        agents[agent.agent_id] = agent

    lead_count = sum(1 for agent in agents.values() if agent.role == "lead")
    if agents and lead_count != 1:
        errors.append(f"{agents_dir}: expected exactly 1 lead agent, found {lead_count}")

    if errors or owner is None:
        raise RegistryValidationError(errors)

    return RegistryBundle(
        owner=owner,
        products=products,
        agents=agents,
        repo_root=resolved_repo_root,
        week2_repo_root=resolved_week2_root,
    )
