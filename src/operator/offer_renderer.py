"""Deterministic renderer keeping OFFER.md derived directly from registries/products/*.yaml."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from operator_agent.registry import load_registries

from schemas.product import CapabilityClaim, ProductRegistry


def _format_evidence_cell(claim: CapabilityClaim) -> str:
    if claim.evidence_status == "verified" and claim.evidence_path:
        if claim.evidence_repo == "self":
            return f"[{claim.evidence_path}]({claim.evidence_path})"
        return f"`week2:{claim.evidence_path}`"
    return "`[PENDING: supply real repository evidence path]`"


def _format_delivery_line(product: ProductRegistry) -> str:
    delivery = product.delivery
    details: list[str] = []
    if delivery.factory_contract is not None:
        fc = delivery.factory_contract
        details.append(f"SKU: `{fc.product_sku}`")
        details.append(f"expected fulfillment: {fc.expected_fulfillment_days} days")
        details.append(f"status poll interval: {fc.poll_interval_hours}h")
    if delivery.checklist_path:
        details.append(f"checklist: [{delivery.checklist_path}]({delivery.checklist_path})")
    suffix = f" ({', '.join(details)})" if details else ""
    return f"- **Delivery Channel:** `{delivery.channel_type}`{suffix}"


def render_offer_markdown(products: Sequence[ProductRegistry]) -> str:
    """Render OFFER.md deterministically from validated ProductRegistry entries."""
    ordered = sorted((p for p in products if p.active), key=lambda p: p.product_id)
    lines: list[str] = [
        "# Product Offer Catalog",
        "",
        (
            "All offers below are derived directly from `registries/products/*.yaml` so sales "
            "copy, agent prompts, and product definitions never disagree."
        ),
    ]

    for index, product in enumerate(ordered, start=1):
        lines.extend(
            [
                "",
                "---",
                "",
                f"## {index}. {product.name} (`{product.product_id}`)",
                f"- **Tagline:** {product.tagline}",
                f"- **Summary:** {product.summary}",
                f"- **Pricing Version:** `{product.pricing_version}`",
                _format_delivery_line(product),
                "",
                "### Pricing",
                "| Tier | Price (USD) | Billing Unit | Turnaround | Included Scope |",
                "| --- | ---: | --- | ---: | --- |",
            ]
        )
        for option in product.pricing:
            lines.append(
                f"| {option.tier_name} | ${option.price_usd:,} | {option.billing_unit} | "
                f"{option.turnaround_days} days | {option.included_scope} |"
            )

        lines.extend(
            [
                "",
                "### Evidence-Backed Capabilities",
                "| Claim ID | Capability Claim | Evidence Source | Status |",
                "| --- | --- | --- | --- |",
            ]
        )
        for claim in product.capabilities:
            lines.append(
                f"| `{claim.id}` | {claim.claim} | {_format_evidence_cell(claim)} | "
                f"`{claim.evidence_status}` |"
            )

        lines.extend(
            [
                "",
                "### Explicitly Out of Scope (Non-Capabilities)",
            ]
        )
        for non_cap in product.non_capabilities:
            lines.append(f"- {non_cap}")

    lines.append("")
    return "\n".join(lines)


def write_offer_markdown(
    repo_root: Path | str,
    *,
    output_path: Path | str | None = None,
    week2_repo_root: Path | str | None = None,
    strict_evidence: bool = False,
) -> str:
    """Load product registries, render OFFER.md, and write it to disk."""
    root = Path(repo_root).resolve()
    bundle = load_registries(
        root,
        week2_repo_root=week2_repo_root,
        strict_evidence=strict_evidence,
    )
    rendered = render_offer_markdown(list(bundle.products.values()))
    target = Path(output_path) if output_path is not None else root / "OFFER.md"
    target.write_text(rendered, encoding="utf-8")
    return rendered


def check_offer_in_sync(
    repo_root: Path | str,
    *,
    offer_path: Path | str | None = None,
    week2_repo_root: Path | str | None = None,
) -> bool:
    """Return True if OFFER.md matches the exact output rendered from registries/products/."""
    root = Path(repo_root).resolve()
    bundle = load_registries(root, week2_repo_root=week2_repo_root, strict_evidence=False)
    expected = render_offer_markdown(list(bundle.products.values()))
    target = Path(offer_path) if offer_path is not None else root / "OFFER.md"
    if not target.is_file():
        return False
    return target.read_text(encoding="utf-8") == expected
