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
        help="Override AUDITOR_MODE ('hybrid' uses hosted model APIs when keys are configured; 'deterministic' runs locally without model calls).",
    )
    parser.add_argument(
        "--max-concurrency",
        type=int,
        default=None,
        help="Max papers audited concurrently.",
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
