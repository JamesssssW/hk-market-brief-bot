#!/usr/bin/env python3
"""CLI entrypoint for Hong Kong Pre-Market, Midday & Post-Market Discord Briefing Bot."""

from __future__ import annotations

import argparse
import json
import logging
import sys

from src.config import load_config
from src.jobs.hk_aftermarket import run_hk_aftermarket
from src.jobs.hk_midday import run_hk_midday
from src.jobs.hk_premarket import run_hk_premarket


def _setup_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Hong Kong Stock Market Pre-Market, Midday & Post-Market Discord Bot"
    )
    parser.add_argument(
        "job",
        choices=["hk-premarket", "hk-midday", "hk-aftermarket", "all"],
        help="Which HK market briefing job to run.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Save Discord JSON payloads under output/ without sending")
    parser.add_argument("--force", action="store_true", help="Bypass weekend and HKEX holiday guard")
    parser.add_argument("--include-sources", action="store_true", help="Include clickable source links in premarket brief")
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")
    args = parser.parse_args(argv)

    _setup_logging(args.verbose)
    config = load_config()
    results: dict[str, object] = {}

    if args.job in ("hk-premarket", "all"):
        results["hk_premarket"] = run_hk_premarket(
            config,
            dry_run=args.dry_run,
            force=args.force,
            include_sources=args.include_sources,
        )

    if args.job in ("hk-midday", "all"):
        results["hk_midday"] = run_hk_midday(
            config,
            dry_run=args.dry_run,
            force=args.force,
        )

    if args.job in ("hk-aftermarket", "all"):
        results["hk_aftermarket"] = run_hk_aftermarket(
            config,
            dry_run=args.dry_run,
            force=args.force,
        )

    print(json.dumps(results, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
