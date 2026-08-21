"""
Entry point for the CEIDG Data Ingestion Pipeline.
Executes synchronization using CeidgPipeline with configurable CLI arguments.
"""
import argparse
from datetime import date, timedelta
from pipelines.ceidg_pipeline import CeidgPipeline


def main():
    parser = argparse.ArgumentParser(description="DamData CEIDG Data Ingestion Pipeline")
    parser.add_argument(
        "pages_positional",
        type=int,
        nargs="?",
        default=None,
        help="Optional: number of pages to fetch (e.g. 'python fetch_ceidg.py 2')."
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Fetch full historical database without date limits."
    )
    parser.add_argument(
        "--days",
        type=int,
        default=None,
        help="Number of past days to fetch (e.g. --days 30 for the last month)."
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=None,
        help="Limit number of pages to fetch (e.g. --pages 5)."
    )
    parser.add_argument(
        "--page-size",
        type=int,
        default=25,
        help="Records per API page (default: 25)."
    )

    args = parser.parse_args()

    # Allow either positional (python fetch_ceidg.py 2) or flag (python fetch_ceidg.py --pages 2)
    max_pages = args.pages or args.pages_positional

    date_from = None
    date_to = None

    if args.days:
        date_to = date.today()
        date_from = date.today() - timedelta(days=args.days)

    pipeline = CeidgPipeline()
    pipeline.run_sync(
        date_from=date_from,
        date_to=date_to,
        page_size=args.page_size,
        max_pages=max_pages,
        full_history=args.full
    )


if __name__ == "__main__":
    main()
