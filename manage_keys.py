"""
CLI Utility for DamData API Key Generation, Inspection, and Revocation.

Usage Examples:
    # 1. Create a new PRO API key for a client:
    python manage_keys.py create --name "POS Distribution Warsaw" --tier PRO

    # 2. Create a 7-day TRIAL key:
    python manage_keys.py create --name "Test Trial Client" --tier TRIAL --expires-days 7

    # 3. List all API keys:
    python manage_keys.py list

    # 4. Revoke a key by prefix:
    python manage_keys.py revoke dam_live_8f9a2b7c
"""

import argparse
import sys
from datetime import UTC, datetime, timedelta

import psycopg

from api.config import get_settings
from api.schemas.auth import TIER_CONFIG, PlanTier
from api.security import generate_api_key


def create_key(
    name: str,
    tier_str: str,
    rate_limit: int | None = None,
    monthly_quota: int | None = None,
    expires_days: int | None = None,
    conn_str: str | None = None,
):
    """Generates and stores a new API key in PostgreSQL."""
    try:
        tier = PlanTier(tier_str.upper())
    except ValueError:
        print(f"❌ Invalid tier: '{tier_str}'. Valid options: {', '.join([t.value for t in PlanTier])}")
        sys.exit(1)

    tier_cfg = TIER_CONFIG.get(tier, {})
    eff_rate_limit = rate_limit if rate_limit is not None else tier_cfg.get("rate_limit_per_minute", 120)
    eff_quota = monthly_quota if monthly_quota is not None else tier_cfg.get("monthly_quota", 5000)

    expires_at = None
    if expires_days:
        expires_at = datetime.now(UTC) + timedelta(days=expires_days)
    elif tier == PlanTier.TRIAL:
        # Default 7 days for Trial if not specified
        expires_at = datetime.now(UTC) + timedelta(days=7)

    raw_key, prefix, key_hash = generate_api_key()

    if not conn_str:
        conn_str = get_settings().database_conn_str

    with psycopg.connect(conn_str) as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO api_keys (name, prefix, key_hash, tier, rate_limit_per_minute, monthly_quota, expires_at)
            VALUES (%(name)s, %(prefix)s, %(key_hash)s, %(tier)s, %(rate_limit)s, %(quota)s, %(expires_at)s)
            RETURNING id, created_at;
            """,
            {
                "name": name,
                "prefix": prefix,
                "key_hash": key_hash,
                "tier": tier.value,
                "rate_limit": eff_rate_limit,
                "quota": eff_quota,
                "expires_at": expires_at,
            },
        )
        row = cur.fetchone()
        conn.commit()

    key_id, created_at = row

    print("\n" + "=" * 70)
    print("🔑 NEW DAMDATA API KEY CREATED SUCCESSFULLY")
    print("=" * 70)
    print(f"🆔 Key ID:        {key_id}")
    print(f"🏷️ Name:          {name}")
    print(f"👑 Tier:          {tier.value}")
    print(f"⚡ Rate Limit:    {eff_rate_limit} requests / minute")
    print(f"📊 Monthly Quota: {eff_quota or 'Unlimited'}")
    print(f"⏳ Expires At:    {expires_at.strftime('%Y-%m-%d %H:%M:%S UTC') if expires_at else 'Never'}")
    print("-" * 70)
    print("🚨 RAW API KEY (COPY NOW - WILL NOT BE SHOWN AGAIN):")
    print(f"\n   \033[1;32m{raw_key}\033[0m\n")
    print("=" * 70)


def list_keys(conn_str: str | None = None):
    """Lists all stored API keys (with masked secrets)."""
    if not conn_str:
        conn_str = get_settings().database_conn_str

    with psycopg.connect(conn_str) as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT id, name, prefix, tier, rate_limit_per_minute, monthly_quota,
                   is_active, expires_at, last_used_at, created_at
            FROM api_keys
            ORDER BY created_at DESC;
        """)
        rows = cur.fetchall()

    if not rows:
        print("\nℹ️ No API keys found in database.")
        return

    print("\n" + "=" * 110)
    print(f"{'PREFIX':<20} | {'NAME':<25} | {'TIER':<10} | {'LIMIT/MIN':<10} | {'STATUS':<8} | {'LAST USED':<20}")
    print("-" * 110)
    for r in rows:
        status_str = "ACTIVE" if r[6] else "REVOKED"
        last_used = r[8].strftime("%Y-%m-%d %H:%M") if r[8] else "Never"
        print(f"{r[2] + '...':<20} | {r[1][:25]:<25} | {r[3]:<10} | {r[4]:<10} | {status_str:<8} | {last_used:<20}")
    print("=" * 110 + "\n")


def revoke_key(identifier: str, conn_str: str | None = None):
    """Deactivates an API key by prefix or UUID."""
    if not conn_str:
        conn_str = get_settings().database_conn_str

    with psycopg.connect(conn_str) as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE api_keys
            SET is_active = FALSE, updated_at = CURRENT_TIMESTAMP
            WHERE prefix = %(id)s OR prefix LIKE %(id_like)s OR id::text = %(id)s
            RETURNING id, name, prefix;
            """,
            {"id": identifier, "id_like": f"{identifier}%"},
        )
        row = cur.fetchone()
        conn.commit()

    if row:
        print(f"\n✅ Successfully revoked API key '{row[1]}' (Prefix: {row[2]}) [ID: {row[0]}]\n")
    else:
        print(f"\n❌ No active API key found matching identifier '{identifier}'.\n")


def main():
    parser = argparse.ArgumentParser(description="DamData API Key CLI Management")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # create
    create_parser = subparsers.add_parser("create", help="Create a new API key")
    create_parser.add_argument("--name", required=True, help="Name of client or integration")
    create_parser.add_argument(
        "--tier",
        default="PRO",
        choices=["TRIAL", "BASIC", "PRO", "ENTERPRISE", "PARTNER"],
        help="Subscription plan tier (Default: PRO)",
    )
    create_parser.add_argument("--rate-limit", type=int, help="Custom requests per minute limit")
    create_parser.add_argument("--monthly-quota", type=int, help="Custom monthly record quota")
    create_parser.add_argument("--expires-days", type=int, help="Days until expiration (e.g. 7 for trial)")

    # list
    subparsers.add_parser("list", help="List all API keys")

    # revoke
    revoke_parser = subparsers.add_parser("revoke", help="Revoke/deactivate an API key")
    revoke_parser.add_argument("identifier", help="Key prefix (e.g. dam_live_8f9a) or UUID")

    args = parser.parse_args()

    if args.command == "create":
        create_key(
            name=args.name,
            tier_str=args.tier,
            rate_limit=args.rate_limit,
            monthly_quota=args.monthly_quota,
            expires_days=args.expires_days,
        )
    elif args.command == "list":
        list_keys()
    elif args.command == "revoke":
        revoke_key(identifier=args.identifier)


if __name__ == "__main__":
    main()
