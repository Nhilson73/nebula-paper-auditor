"""Allow `python -m paper_auditor --collection ... --output ...` execution."""

from paper_auditor.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
