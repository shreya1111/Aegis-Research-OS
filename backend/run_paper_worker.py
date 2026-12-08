#!/usr/bin/env python
"""CLI script to run the Paper Studio background worker.

Usage:
    python run_paper_worker.py [--worker-id WORKER_ID] [--poll-interval SECONDS]

Example:
    python run_paper_worker.py --worker-id worker-01 --poll-interval 5
"""

import argparse
import asyncio
import sys
from pathlib import Path

# Add app to path
sys.path.insert(0, str(Path(__file__).parent))

from app.core.logging import configure_logging
from app.workers.paper_worker import PaperWorker


def parse_args() -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        description="Run Paper Studio background worker",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    parser.add_argument(
        "--worker-id",
        type=str,
        default=None,
        help="Unique worker identifier (auto-generated if not provided)",
    )

    parser.add_argument(
        "--poll-interval",
        type=int,
        default=10,
        help="Job polling interval in seconds",
    )

    parser.add_argument(
        "--lease-duration",
        type=int,
        default=60,
        help="Job lease duration in minutes",
    )

    return parser.parse_args()


async def run_with_args() -> None:
    """Run worker with CLI arguments."""
    args = parse_args()

    worker = PaperWorker(
        worker_id=args.worker_id,
        poll_interval_seconds=args.poll_interval,
        lease_duration_minutes=args.lease_duration,
    )

    configure_logging(worker.settings.log_level)

    try:
        await worker.start()
    except KeyboardInterrupt:
        print("\nWorker interrupted by user")
        await worker.stop()
    except Exception as e:
        print(f"Worker failed: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(run_with_args())
