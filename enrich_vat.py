"""
CLI Entry point for the VAT Whitelist Enricher.
Verifies taxpayer VAT status using the official Ministry of Finance (MF) White List API.
"""
import argparse
from clients.vat_client import VatWhitelistClient
from pipelines.vat_enricher import VatEnricher


def main():
    parser = argparse.ArgumentParser(description="DamData VAT Whitelist Enricher")
    parser.add_argument("--limit", type=int, default=None, help="Maximum number of entities to verify.")
    parser.add_argument("--batch-size", type=int, default=30, help="Batch size per MF API call (max 30).")
    parser.add_argument("--days-stale", type=int, default=30, help="Re-verify entities older than N days.")
    parser.add_argument("--nip", type=str, default=None, help="Directly verify a single NIP and display result.")

    args = parser.parse_args()

    if args.nip:
        client = VatWhitelistClient()
        print(f"🔍 Checking NIP {args.nip} on MF White List...")
        subject, req_id = client.check_single_nip(args.nip)
        if subject:
            print(f"✅ Found: {subject.name}")
            print(f"   Status VAT: {subject.statusVat}")
            print(f"   Bank accounts: {subject.accountNumbers}")
            print(f"   Request ID: {req_id}")
        else:
            print(f"❌ NIP {args.nip} not registered as active VAT payer.")
        return

    enricher = VatEnricher()
    enricher.run_enrichment(
        limit=args.limit,
        batch_size=args.batch_size,
        days_stale=args.days_stale
    )


if __name__ == "__main__":
    main()
