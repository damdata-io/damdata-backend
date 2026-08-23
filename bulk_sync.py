"""
DamData CEE - Overnight Bulk Ingestion & Enrichment Script.
Supports both constrained batch runs with custom limits and 100% unlimited full historical synchronization.
"""

import argparse
import time
from datetime import date, timedelta

from dotenv import load_dotenv

from db.deduplicate import DataIntegrityManager
from pipelines.ceidg_pipeline import CeidgPipeline
from pipelines.krs_pipeline import KrsPipeline
from pipelines.vat_enricher import VatEnricher

load_dotenv()


def main():
    parser = argparse.ArgumentParser(description="DamData Overnight Bulk Ingestion Engine")
    parser.add_argument(
        "--full",
        "--full-history",
        dest="full",
        action="store_true",
        help="FULL UNLIMITED MODE: Disables all limits and downloads all historical data from CEIDG, KRS, and VAT.",
    )
    parser.add_argument(
        "--mode",
        choices=["all", "ceidg", "krs", "vat", "dedup"],
        default="all",
        help="Which pipeline to run (default: all)",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        help="Number of past days to sync for CEIDG/KRS (default: 30 days, ignored in --full mode)",
    )
    parser.add_argument(
        "--ceidg-max-pages",
        type=int,
        default=50,
        help="Max CEIDG pages to fetch in standard mode (default: 50 pages / 1250 records)",
    )
    parser.add_argument(
        "--krs-limit",
        type=int,
        default=2000,
        help="Max KRS records to fetch in standard mode (default: 2000)",
    )
    parser.add_argument(
        "--vat-limit",
        type=int,
        default=5000,
        help="Max companies to verify on VAT White List in standard mode (default: 5000)",
    )

    args = parser.parse_args()

    start_time = time.time()
    today = date.today()

    # Determine limits based on --full flag
    if args.full:
        is_full = True
        date_from = date(2018, 1, 1)
        ceidg_pages = None
        krs_limit = None
        vat_limit = None
        mode_desc = "⚡ FULL UNLIMITED HISTORICAL MODE (Zero limits - fetching ALL available records from 2018)"
    else:
        is_full = False
        date_from = today - timedelta(days=args.days)
        ceidg_pages = args.ceidg_max_pages
        krs_limit = args.krs_limit
        vat_limit = args.vat_limit
        mode_desc = (
            f"CONSTRAINED BATCH ({args.days} days history, KRS={krs_limit}, CEIDG={ceidg_pages} pages, VAT={vat_limit})"
        )

    print("\n" + "=" * 75)
    print("🚀 DAMDATA CEE - BULK INGESTION RUNNER")
    print("=" * 75)
    print(f"⚙️ Execution Mode: {mode_desc}")
    print(f"📅 Date Range: {date_from if date_from else 'FROM INCEPTION'} -> {today}")
    print(f"🎯 Target Pipelines: {args.mode.upper()}")
    print("=" * 75 + "\n")

    # 1. KRS Pipeline (Hourly Bulletin supports recent change history)
    if args.mode in ("all", "krs"):
        krs_date_from = today - timedelta(days=min(args.days if not args.full else 30, 30))
        print(f"🏢 [1/4] Starting KRS Bulk Ingestion ({krs_date_from} -> {today})...")
        try:
            krs_pipe = KrsPipeline()
            krs_pipe.run_sync(
                date_from=krs_date_from,
                date_to=today,
                limit=krs_limit,
            )
        except Exception as e:
            print(f"⚠️ [KRS Error] {e}")

    # 2. CEIDG Pipeline (Paginates through full historical register)
    if args.mode in ("all", "ceidg"):
        print(f"\n🏪 [2/4] Starting CEIDG Bulk Ingestion ({date_from} -> {today})...")
        try:
            ceidg_pipe = CeidgPipeline()
            ceidg_pipe.run_sync(
                date_from=date_from,
                date_to=today,
                page_size=25,
                max_pages=ceidg_pages,
                full_history=is_full,
            )
        except Exception as e:
            print(f"⚠️ [CEIDG Error] {e}")

    # 3. VAT White List Enrichment
    if args.mode in ("all", "vat"):
        print("\n🇵🇱 [3/4] Starting MF VAT White List Batch Verification & IBAN Enrichment...")
        try:
            vat_enricher = VatEnricher()
            vat_enricher.run_enrichment(limit=vat_limit, batch_size=30)
        except Exception as e:
            print(f"⚠️ [VAT Error] {e}")

    # 4. Data Integrity & Deduplication Audit
    if args.mode in ("all", "dedup"):
        print("\n🔍 [4/4] Running Cross-Register Entity Resolution & Deduplication...")
        try:
            integrity_mgr = DataIntegrityManager()
            integrity_mgr.scan_and_report()
        except Exception as e:
            print(f"⚠️ [Dedup Error] {e}")

    elapsed = time.time() - start_time
    print("\n" + "=" * 75)
    print(f"🏁 Ingestion Completed in {elapsed:.1f} seconds ({elapsed / 60:.1f} minutes).")
    print("=" * 75 + "\n")


if __name__ == "__main__":
    main()
