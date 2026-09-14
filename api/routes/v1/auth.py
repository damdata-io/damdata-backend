"""
Authentication Endpoints: Registration, Login, JWT Token Refresh, Logout, and Profile.
"""

import hashlib
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from psycopg import sql
from psycopg.errors import UniqueViolation

from api.database import get_db
from api.dependencies import get_current_user, verify_api_key
from api.schemas.auth import (
    ApiKeyInfoResponse,
    ApiKeyRecord,
    ForgotPasswordRequest,
    RefreshTokenRequest,
    ResetPasswordRequest,
    TokenResponse,
    UpdateUserProfileRequest,
    UserLoginRequest,
    UserProfileResponse,
    UserRegisterRequest,
)
from api.security import (
    create_access_token,
    create_featurebase_jwt,
    decode_access_token,
    generate_api_key,
    generate_refresh_token,
    hash_password,
    verify_password,
)
from clients.email_client import email_service

router = APIRouter(prefix="/auth", tags=["Authentication"])


# ------------------------------------------------------------------------------
# 1. User Registration (Instant Onboarding & 7-Day Trial)
# ------------------------------------------------------------------------------
@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register New User Account",
    description="Creates a new customer account, starts 7-day TRIAL, generates primary API key, and returns JWT session.",
)
async def register_user(
    payload: UserRegisterRequest,
    background_tasks: BackgroundTasks,
    db=Depends(get_db),
) -> TokenResponse:
    email_clean = payload.email.strip().lower()

    # 1. Check if email is already registered
    async with db.cursor() as cur:
        await cur.execute("SELECT id FROM users WHERE email = %(email)s;", {"email": email_clean})
        existing = await cur.fetchone()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email address already exists.",
            )

        # 2. Hash password and insert user
        pwd_hash = hash_password(payload.password)
        trial_expiry = datetime.now(UTC) + timedelta(days=7)
        pref_lang = payload.preferred_language.strip().lower() if payload.preferred_language in ("pl", "en") else "pl"

        try:
            await cur.execute(
                """
                INSERT INTO users (email, password_hash, full_name, company_name, tier, trial_ends_at, marketing_opt_in, preferred_language)
                VALUES (%(email)s, %(password_hash)s, %(full_name)s, %(company_name)s, 'TRIAL', %(trial_ends_at)s, %(marketing_opt_in)s, %(preferred_language)s)
                RETURNING id, email, full_name, company_name, tier, trial_ends_at, exports_count, created_at, preferred_language;
                """,
                {
                    "email": email_clean,
                    "password_hash": pwd_hash,
                    "full_name": payload.full_name.strip(),
                    "company_name": payload.company_name.strip() if payload.company_name else None,
                    "trial_ends_at": trial_expiry,
                    "marketing_opt_in": payload.marketing_opt_in,
                    "preferred_language": pref_lang,
                },
            )
            user_row = await cur.fetchone()
        except UniqueViolation:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email address already exists.",
            ) from None
        user_id = user_row[0]

        if payload.marketing_opt_in:
            await cur.execute(
                """
                INSERT INTO newsletter_subscribers (email, source, is_active, unsubscribed_at)
                VALUES (%(email)s, 'REGISTRATION', TRUE, NULL)
                ON CONFLICT (email) DO UPDATE
                SET is_active = TRUE, unsubscribed_at = NULL, updated_at = CURRENT_TIMESTAMP;
                """,
                {"email": email_clean},
            )

        # 3. Automatically generate primary API key
        raw_api_key, prefix, key_hash = generate_api_key("dam_live")
        await cur.execute(
            """
            INSERT INTO api_keys (user_id, name, prefix, key_hash, tier, rate_limit_per_minute, monthly_quota, expires_at)
            VALUES (%(user_id)s, 'Default Primary Key', %(prefix)s, %(key_hash)s, 'TRIAL', 10, 50, %(expires_at)s);
            """,
            {
                "user_id": user_id,
                "prefix": prefix,
                "key_hash": key_hash,
                "expires_at": trial_expiry,
            },
        )

        # 4. Generate JWT Access Token + Refresh Token
        access_token = create_access_token({"sub": str(user_id), "email": email_clean, "tier": "TRIAL"})
        raw_refresh, refresh_hash = generate_refresh_token()
        refresh_expiry = datetime.now(UTC) + timedelta(days=30)

        await cur.execute(
            """
            INSERT INTO refresh_tokens (user_id, token_hash, expires_at)
            VALUES (%(user_id)s, %(token_hash)s, %(expires_at)s);
            """,
            {
                "user_id": user_id,
                "token_hash": refresh_hash,
                "expires_at": refresh_expiry,
            },
        )
        await db.commit()

    fb_jwt = create_featurebase_jwt(
        user_id=user_row[0],
        email=user_row[1],
        name=user_row[2],
        custom_fields={"tier": user_row[4], "company": user_row[3]},
    )

    user_profile = UserProfileResponse(
        id=str(user_row[0]),
        email=user_row[1],
        full_name=user_row[2],
        company_name=user_row[3],
        tier=user_row[4],
        trial_ends_at=user_row[5],
        exports_count=user_row[6],
        preferred_language=str(user_row[8]),
        featurebase_jwt=fb_jwt,
        created_at=user_row[7],
    )

    # Dispatch welcome onboarding email asynchronously in background
    background_tasks.add_task(
        email_service.send_welcome_email,
        email=email_clean,
        full_name=payload.full_name.strip(),
        api_key=raw_api_key,
        lang=pref_lang,
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        token_type="bearer",
        expires_in=900,
        user=user_profile,
        initial_api_key=raw_api_key,
    )


# ------------------------------------------------------------------------------
# 2. User Login
# ------------------------------------------------------------------------------
@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Login with Email and Password",
    description="Authenticates user credentials and issues a short-lived access token and a 30-day refresh token.",
)
async def login_user(
    payload: UserLoginRequest,
    db=Depends(get_db),
) -> TokenResponse:
    email_clean = payload.email.strip().lower()

    async with db.cursor() as cur:
        await cur.execute(
            """
            SELECT id, email, password_hash, full_name, company_name, tier, trial_ends_at, exports_count, created_at, is_active, COALESCE(is_admin, FALSE), COALESCE(marketing_opt_in, TRUE), COALESCE(preferred_language, 'pl'), (stripe_customer_id IS NOT NULL AND stripe_customer_id != '')
            FROM users
            WHERE email = %(email)s;
            """,
            {"email": email_clean},
        )
        user_row = await cur.fetchone()

        if not user_row:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )

        (
            user_id,
            email,
            pwd_hash,
            full_name,
            company_name,
            tier,
            trial_ends,
            exports_count,
            created_at,
            is_active,
            is_admin,
            marketing_opt_in,
            preferred_language,
            has_stripe_customer,
        ) = user_row

        if not is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your account has been deactivated. Please contact support@damdata.io.",
            )

        if not verify_password(payload.password, pwd_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )

        # Generate fresh tokens
        access_token = create_access_token({"sub": str(user_id), "email": email, "tier": tier})
        raw_refresh, refresh_hash = generate_refresh_token()
        refresh_expiry = datetime.now(UTC) + timedelta(days=30)

        await cur.execute(
            """
            INSERT INTO refresh_tokens (user_id, token_hash, expires_at)
            VALUES (%(user_id)s, %(token_hash)s, %(expires_at)s);
            """,
            {
                "user_id": user_id,
                "token_hash": refresh_hash,
                "expires_at": refresh_expiry,
            },
        )
    await db.commit()
    fb_jwt = create_featurebase_jwt(
        user_id=user_id,
        email=email,
        name=full_name,
        custom_fields={"tier": tier, "company": company_name},
    )

    user_profile = UserProfileResponse(
        id=str(user_id),
        email=email,
        full_name=full_name,
        company_name=company_name,
        tier=tier,
        trial_ends_at=trial_ends,
        exports_count=exports_count,
        is_admin=bool(is_admin),
        marketing_opt_in=bool(marketing_opt_in),
        preferred_language=str(preferred_language),
        has_stripe_customer=bool(has_stripe_customer),
        featurebase_jwt=fb_jwt,
        created_at=created_at,
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        token_type="bearer",
        expires_in=900,
        user=user_profile,
    )


# ------------------------------------------------------------------------------
# 3. Dual-Token Rotation (Silent Background Refresh)
# ------------------------------------------------------------------------------
@router.post(
    "/refresh",
    response_model=TokenResponse,
    summary="Refresh Session Access Token",
    description="Rotates refresh token and returns a new 15-minute access token without prompting for re-login.",
)
async def refresh_access_token(
    payload: RefreshTokenRequest,
    db=Depends(get_db),
) -> TokenResponse:
    token_hash = hashlib.sha256(payload.refresh_token.strip().encode("utf-8")).hexdigest()

    async with db.cursor() as cur:
        await cur.execute(
            """
            DELETE FROM refresh_tokens
            WHERE token_hash = %(token_hash)s
            RETURNING id, user_id, expires_at;
            """,
            {"token_hash": token_hash},
        )
        ref_row = await cur.fetchone()

        if not ref_row:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or revoked refresh token. Please sign in again.",
            )

        ref_id, user_id, expires_at = ref_row

        if expires_at < datetime.now(UTC):
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh token expired. Please sign in again.",
            )

        await cur.execute(
            """
            SELECT id, email, full_name, company_name, tier, trial_ends_at, exports_count, created_at, is_active, COALESCE(is_admin, FALSE), COALESCE(marketing_opt_in, TRUE), COALESCE(preferred_language, 'pl'), (stripe_customer_id IS NOT NULL AND stripe_customer_id != '')
            FROM users
            WHERE id = %(user_id)s;
            """,
            {"user_id": user_id},
        )
        user_row = await cur.fetchone()
        if not user_row:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User account not found or removed.",
            )

        (
            _,
            email,
            full_name,
            company_name,
            tier,
            trial_ends,
            exports_count,
            created_at,
            is_active,
            is_admin,
            marketing_opt_in,
            preferred_language,
            has_stripe_customer,
        ) = user_row

        if not is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User account is deactivated.",
            )

        # Generate new pair
        access_token = create_access_token({"sub": str(user_id), "email": email, "tier": tier})
        new_raw_refresh, new_refresh_hash = generate_refresh_token()
        new_refresh_expiry = datetime.now(UTC) + timedelta(days=30)

        await cur.execute(
            """
            INSERT INTO refresh_tokens (user_id, token_hash, expires_at)
            VALUES (%(user_id)s, %(token_hash)s, %(expires_at)s);
            """,
            {
                "user_id": user_id,
                "token_hash": new_refresh_hash,
                "expires_at": new_refresh_expiry,
            },
        )
    await db.commit()
    fb_jwt = create_featurebase_jwt(
        user_id=user_id,
        email=email,
        name=full_name,
        custom_fields={"tier": tier, "company": company_name},
    )

    user_profile = UserProfileResponse(
        id=str(user_id),
        email=email,
        full_name=full_name,
        company_name=company_name,
        tier=tier,
        trial_ends_at=trial_ends,
        exports_count=exports_count,
        is_admin=bool(is_admin),
        marketing_opt_in=bool(marketing_opt_in),
        preferred_language=str(preferred_language),
        has_stripe_customer=bool(has_stripe_customer),
        featurebase_jwt=fb_jwt,
        created_at=created_at,
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=new_raw_refresh,
        token_type="bearer",
        expires_in=900,
        user=user_profile,
    )


# ------------------------------------------------------------------------------
# 4. User Profile Query & Update
# ------------------------------------------------------------------------------
@router.get(
    "/profile",
    response_model=UserProfileResponse,
    summary="Get Current User Profile",
)
async def get_user_profile(
    current_user: UserProfileResponse = Depends(get_current_user),
) -> UserProfileResponse:
    """Returns the authenticated user profile and notification preferences."""
    return current_user


@router.patch(
    "/profile",
    response_model=UserProfileResponse,
    summary="Update User Profile and Marketing Preferences",
    description="Updates user display name, company name, communication language, and newsletter marketing preferences.",
)
async def update_user_profile(
    payload: UpdateUserProfileRequest,
    current_user: UserProfileResponse = Depends(get_current_user),
    db=Depends(get_db),
) -> UserProfileResponse:
    """Updates user information and syncs newsletter subscription state."""
    async with db.cursor() as cur:
        updates = []
        params = {"id": current_user.id}

        if payload.full_name is not None:
            updates.append("full_name = %(full_name)s")
            params["full_name"] = payload.full_name.strip()

        if payload.company_name is not None:
            updates.append("company_name = %(company_name)s")
            params["company_name"] = payload.company_name.strip() or None

        if payload.preferred_language is not None:
            lang_clean = payload.preferred_language.strip().lower()
            if lang_clean in ("pl", "en"):
                updates.append("preferred_language = %(preferred_language)s")
                params["preferred_language"] = lang_clean

        if payload.marketing_opt_in is not None:
            updates.append("marketing_opt_in = %(marketing_opt_in)s")
            params["marketing_opt_in"] = payload.marketing_opt_in
            if not payload.marketing_opt_in:
                updates.append("unsubscribed_at = CURRENT_TIMESTAMP")
                await cur.execute(
                    "UPDATE newsletter_subscribers SET is_active = FALSE, unsubscribed_at = CURRENT_TIMESTAMP WHERE email = %(email)s;",
                    {"email": current_user.email},
                )
            else:
                updates.append("unsubscribed_at = NULL")
                await cur.execute(
                    """
                    INSERT INTO newsletter_subscribers (email, source, is_active, unsubscribed_at)
                    VALUES (%(email)s, 'SETTINGS', TRUE, NULL)
                    ON CONFLICT (email) DO UPDATE SET is_active = TRUE, unsubscribed_at = NULL, updated_at = CURRENT_TIMESTAMP;
                    """,
                    {"email": current_user.email},
                )

        if updates:
            set_clauses = [sql.SQL(u) for u in updates]
            query = sql.SQL("UPDATE users SET {fields}, updated_at = CURRENT_TIMESTAMP WHERE id = %(id)s").format(
                fields=sql.SQL(", ").join(set_clauses)
            )
            await cur.execute(query, params)
            await db.commit()

        await cur.execute(
            """
            SELECT id, email, full_name, company_name, tier, trial_ends_at, exports_count, created_at, COALESCE(is_admin, FALSE), COALESCE(marketing_opt_in, TRUE), COALESCE(preferred_language, 'pl'), (stripe_customer_id IS NOT NULL AND stripe_customer_id != '')
            FROM users WHERE id = %(id)s;
            """,
            {"id": current_user.id},
        )
        row = await cur.fetchone()

    fb_jwt = create_featurebase_jwt(
        user_id=row[0],
        email=row[1],
        name=row[2],
        custom_fields={"tier": row[4], "company": row[3]},
    )

    return UserProfileResponse(
        id=str(row[0]),
        email=row[1],
        full_name=row[2],
        company_name=row[3],
        tier=row[4],
        trial_ends_at=row[5],
        exports_count=row[6],
        created_at=row[7],
        is_admin=bool(row[8]),
        marketing_opt_in=bool(row[9]),
        preferred_language=str(row[10]),
        has_stripe_customer=bool(row[11]),
        featurebase_jwt=fb_jwt,
    )


# ------------------------------------------------------------------------------
# 4. User Logout
# ------------------------------------------------------------------------------
@router.post(
    "/logout",
    status_code=status.HTTP_200_OK,
    summary="Logout User",
    description="Revokes current refresh token, invalidating the persistent session.",
)
async def logout_user(
    payload: RefreshTokenRequest,
    db=Depends(get_db),
):
    token_hash = hashlib.sha256(payload.refresh_token.strip().encode("utf-8")).hexdigest()
    async with db.cursor() as cur:
        await cur.execute("DELETE FROM refresh_tokens WHERE token_hash = %(token_hash)s;", {"token_hash": token_hash})
        await db.commit()

    return {"message": "Logged out successfully."}


# ------------------------------------------------------------------------------
# 5. API Key Metadata Inspector (Legacy and Key verification)
# ------------------------------------------------------------------------------
@router.get(
    "/me",
    response_model=ApiKeyInfoResponse,
    summary="Inspect Current API Key",
    description="Returns metadata, rate limits, tier, and expiration details for the provided X-API-Key.",
)
async def get_current_key_info(current_key: ApiKeyRecord = Depends(verify_api_key)) -> ApiKeyInfoResponse:
    """Returns authenticated API key metadata."""
    return ApiKeyInfoResponse(
        id=current_key.id,
        name=current_key.name,
        prefix=current_key.prefix,
        tier=current_key.tier,
        rate_limit_per_minute=current_key.rate_limit_per_minute,
        monthly_quota=current_key.monthly_quota,
        is_active=current_key.is_active,
        expires_at=current_key.expires_at,
        last_used_at=current_key.last_used_at,
        created_at=current_key.created_at,
    )


# ------------------------------------------------------------------------------
# 6. User Profile (Session Profile via JWT Bearer)
# ------------------------------------------------------------------------------
@router.get(
    "/user-profile",
    response_model=UserProfileResponse,
    summary="Current User Profile",
    description="Returns current authenticated user profile via Bearer JWT token.",
)
async def get_my_profile(current_user: UserProfileResponse = Depends(get_current_user)) -> UserProfileResponse:
    return current_user


# ------------------------------------------------------------------------------
# 7. Password Reset Flow (Forgot Password & Reset Token Verification)
# ------------------------------------------------------------------------------
@router.post(
    "/forgot-password",
    summary="Request Password Reset Link",
    description="Generates a secure password reset token and dispatches reset instructions to the user email in their preferred language.",
)
async def forgot_password(
    payload: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
    db=Depends(get_db),
):
    email_clean = payload.email.strip().lower()

    async with db.cursor() as cur:
        await cur.execute(
            "SELECT id, COALESCE(preferred_language, 'pl') FROM users WHERE email = %(email)s AND is_active = TRUE;",
            {"email": email_clean},
        )
        row = await cur.fetchone()

    if row:
        user_id = row[0]
        user_lang = str(row[1]) if len(row) > 1 and row[1] in ("pl", "en") else "pl"
        reset_token = create_access_token(
            data={"sub": str(user_id), "type": "pwd_reset", "email": email_clean},
            expires_delta=timedelta(hours=1),
        )
        background_tasks.add_task(
            email_service.send_password_reset_email,
            email=email_clean,
            reset_token=reset_token,
            lang=user_lang,
        )

    return {"message": "If an account with that email exists, password reset instructions have been sent."}


@router.post(
    "/reset-password",
    summary="Execute Password Reset",
    description="Verifies the password reset token and updates the account password.",
)
async def reset_password(
    payload: ResetPasswordRequest,
    db=Depends(get_db),
):
    token_data = decode_access_token(payload.token)
    if not token_data or token_data.get("type") != "pwd_reset" or not token_data.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired password reset link. Please request a new link.",
        )

    user_id = token_data["sub"]
    new_hash = hash_password(payload.new_password)

    async with db.cursor() as cur:
        await cur.execute(
            """
            UPDATE users
            SET password_hash = %(hash)s, updated_at = NOW()
            WHERE id = %(id)s AND is_active = TRUE
            RETURNING id;
            """,
            {"hash": new_hash, "id": user_id},
        )
        updated = await cur.fetchone()
        if not updated:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User account not found or inactive.",
            )

        # Invalidate all active refresh tokens for the user upon password reset
        await cur.execute(
            "DELETE FROM refresh_tokens WHERE user_id = %(id)s;",
            {"id": user_id},
        )
        await db.commit()

    return {"message": "Your password has been successfully reset. You can now log in with your new credentials."}
