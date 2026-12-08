"""Single-command CLI entrypoint for Nebula Paper Auditor."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from paper_auditor.config import AuditorSettings
from paper_auditor.pipeline.auditor import audit_collection


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="paper-auditor",
        description="Reproducible scientific paper, data, and code auditor (zero external retrieval).",
    )
    parser.add_argument(
        "--collection",
        type=Path,
        required=True,
        help="Path to the supplied scientific paper collection directory.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("./outputs"),
        help="Directory where review dossiers, COLLECTION_SUMMARY.md, and RUN_TELEMETRY.json will be written.",
    )
    parser.add_argument(
        "--mode",
        choices=["hybrid", "deterministic"],
        default=None,
        help="Override AUDITOR_MODE ('hybrid' uses hosted model APIs via env keys; 'deterministic' runs locally at $0.00).",
    )
    parser.add_argument(
        "--max-concurrency",
        type=int,
        default=None,
        help="Max papers audited concurrently.",
    )
    fetch_group = parser.add_mutually_exclusive_group()
    fetch_group.add_argument(
        "--fetch-resources",
        action="store_true",
        default=False,
        help="Enable Rule 5(a)(ii) retrieval of public data/code cited by each paper (even in deterministic mode).",
    )
    fetch_group.add_argument(
        "--no-fetch-resources",
        action="store_true",
        default=False,
        help="Disable Rule 5(a)(ii) cited-resource retrieval (100% local supplied files only).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    settings = AuditorSettings()
    if args.mode:
        settings = settings.model_copy(update={"auditor_mode": args.mode})
    if args.max_concurrency:
        settings = settings.model_copy(update={"max_concurrency": args.max_concurrency})
    if args.fetch_resources:
        settings = settings.model_copy(
            update={"allow_cited_resource_fetch": True, "fetch_in_deterministic_mode": True}
        )
    elif args.no_fetch_resources:
        settings = settings.model_copy(
            update={"allow_cited_resource_fetch": False, "fetch_in_deterministic_mode": False}
        )

    dossiers, summary, telemetry = asyncio.run(
        audit_collection(args.collection, args.output, settings=settings)
    )
    print(
        json.dumps(
            {
                "status": "completed",
                "dossiers_generated": len(dossiers),
                "total_papers": summary.total_papers,
                "shared_data_clusters": len(summary.shared_data_studies),
                "conflicting_findings": len(summary.conflicting_findings),
                "runtime_seconds": telemetry.total_runtime_seconds,
                "estimated_cost_usd": telemetry.estimated_cost_usd,
                "output_dir": str(args.output.resolve()),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
