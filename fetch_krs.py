"""
Entry point for the KRS (National Court Register) Data Ingestion Pipeline.
Fetches new entries and updates for limited liability companies (Sp. z o.o.) and other legal forms.
"""
import argparse
from datetime import date, datetime, timedelta
from pipelines.krs_pipeline import KrsPipeline


def main():
    parser = argparse.ArgumentParser(
        description="DamData KRS (National Court Register) Data Ingestion Pipeline for Sp. z o.o."
    )
    parser.add_argument(
        "krs_positional",
        type=str,
        nargs="?",
        default=None,
        help="Optional: Single KRS number to fetch directly (e.g. 'python fetch_krs.py 0000001721')."
    )
    parser.add_argument(
        "--krs",
        type=str,
        default=None,
        help="One or more comma-separated KRS numbers to fetch directly."
    )
    parser.add_argument(
        "--days",
        type=int,
        default=None,
        help="Number of past days to sync from hourly change bulletin (e.g. --days 2)."
    )
    parser.add_argument(
        "--date",
        type=str,
        default=None,
        help="Specific date to sync in YYYY-MM-DD format (e.g. --date 2026-08-20)."
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of companies to persist."
    )
    parser.add_argument(
        "--all-legal-forms",
        action="store_true",
        help="Include all legal forms (default is Sp. z o.o. only)."
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.15,
        help="Polite delay between API calls in seconds (default: 0.15s)."
    )

    args = parser.parse_args()

    pipeline = KrsPipeline()
    filter_sp_z_oo = not args.all_legal_forms

    # 1. Direct KRS number mode
    target_krs_raw = args.krs or args.krs_positional
    if target_krs_raw:
        krs_list = [k.strip() for k in target_krs_raw.split(",") if k.strip()]
        pipeline.sync_krs_numbers(krs_list, filter_sp_z_oo=filter_sp_z_oo)
        return

    # 2. Date-bounded sync mode
    date_from = None
    date_to = None

    if args.date:
        parsed_d = datetime.strptime(args.date, "%Y-%m-%d").date()
        date_from = parsed_d
        date_to = parsed_d
    elif args.days:
        date_to = date.today()
        date_from = date.today() - timedelta(days=args.days)

    pipeline.run_sync(
        date_from=date_from,
        date_to=date_to,
        filter_sp_z_oo=filter_sp_z_oo,
        limit=args.limit,
        delay_between_requests=args.delay
    )


if __name__ == "__main__":
    main()
