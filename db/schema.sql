-- ==============================================================================
-- DAMDATA DATABASE SCHEMA (PostgreSQL)
-- Universal CEE & European Schema (PL, CZ, SK, RO & future EU markets)
-- ==============================================================================

-- Enable UUID extension for unique primary keys
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
-- Enable Trigram extension for fast fuzzy name search & autocomplete
CREATE EXTENSION IF NOT EXISTS "pg_trgm";

-- ------------------------------------------------------------------------------
-- 1. COMPANIES (Tabela główna - uniwersalna dla CEIDG, KRS, ARES, RPO, ONRC itp.)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS companies (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    country_code VARCHAR(10) NOT NULL DEFAULT 'PL',  -- Kod ISO kraju: 'PL', 'CZ', 'SK', 'RO'
    source VARCHAR(50) NOT NULL,                     -- Źródło: 'CEIDG', 'KRS', 'ARES_CZ', 'RPO_SK', 'ONRC_RO'
    source_id VARCHAR(255),                          -- Wewnętrzne ID w rejestrze źródłowym (np. UUID wpisu)
    legal_form VARCHAR(100) NOT NULL,                -- 'SOLE_PROPRIETORSHIP', 'LLC', 'JOINT_STOCK', 'PARTNERSHIP' itp.
    
    -- Identyfikatory podatkowe i rejestrowe
    tax_id VARCHAR(100),                             -- Numer podatkowy: NIP (PL), DIČ (CZ/SK), CUI/CIF (RO) lub Fallback ID
    vat_id VARCHAR(100),                             -- Numer VAT-UE: np. 'PL1234567890', 'CZ1234567890'
    reg_id VARCHAR(100),                             -- Numer statystyczny/rejestrowy: REGON (PL), IČO (CZ/SK)
    court_id VARCHAR(100),                           -- Rejestr handlowy/sądowy: KRS (PL), Spisová značka (CZ), ONRC (RO)
    
    -- Dane firmy
    name TEXT NOT NULL,                              -- Pełna nazwa firmy
    short_name TEXT,                                 -- Imię i nazwisko właściciela (dla JDG) lub nazwa skrócona
    status VARCHAR(50) NOT NULL DEFAULT 'ACTIVE',    -- 'ACTIVE', 'SUSPENDED', 'INACTIVE', 'LIQUIDATED', 'PENDING'
    
    -- Daty
    registration_date DATE,                          -- Data rejestracji / data wpisu w rejestrze
    start_date DATE,                                 -- Data faktycznego rozpoczęcia działalności
    
    -- Audyt i elastyczność
    raw_data JSONB,                                  -- Oryginalny payload JSON z rejestru rządowego
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,

    -- Zapewnia unikalność w ramach kraju
    CONSTRAINT uq_companies_country_tax UNIQUE (country_code, tax_id)
);

-- Indeksy dla błyskawicznego wyszukiwania i filtrowania leadów
CREATE INDEX IF NOT EXISTS idx_companies_country_tax ON companies(country_code, tax_id);
CREATE INDEX IF NOT EXISTS idx_companies_country_reg ON companies(country_code, reg_id);
CREATE INDEX IF NOT EXISTS idx_companies_country_court ON companies(country_code, court_id);
CREATE INDEX IF NOT EXISTS idx_companies_country_regdate ON companies(country_code, registration_date);
CREATE INDEX IF NOT EXISTS idx_companies_status ON companies(status);
CREATE INDEX IF NOT EXISTS idx_companies_source ON companies(source);
CREATE INDEX IF NOT EXISTS idx_companies_created_at ON companies(created_at);
CREATE INDEX IF NOT EXISTS idx_companies_regdate_created ON companies(registration_date DESC NULLS LAST, created_at DESC);

-- Złożony indeks dla SaaS (filtry leadów: kraj + status + data rejestracji malejąco)
CREATE INDEX IF NOT EXISTS idx_companies_leads_search ON companies(country_code, status, registration_date DESC);

-- Indeks GIN Trigram dla superszybkiego autouzupełniania i wyszukiwania po nazwie firmy
CREATE INDEX IF NOT EXISTS idx_companies_name_trgm ON companies USING gin (name gin_trgm_ops);


-- ------------------------------------------------------------------------------
-- 2. ADDRESSES (Znormalizowane adresy - 1:N z firmą)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS addresses (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    address_type VARCHAR(50) NOT NULL DEFAULT 'MAIN', -- 'MAIN', 'CORRESPONDENCE', 'BRANCH'
    street VARCHAR(255),
    building_no VARCHAR(100),
    apartment_no VARCHAR(100),
    postal_code VARCHAR(50),
    city VARCHAR(255) NOT NULL,
    county VARCHAR(100),                             -- Powiat (PL) / Okres (CZ/SK) / Județ (RO)
    voivodeship VARCHAR(100),                        -- Województwo (PL) / Kraj (CZ/SK) / Regiune (RO)
    country_code VARCHAR(10) NOT NULL DEFAULT 'PL',
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_company_address_type UNIQUE (company_id, address_type)
);

CREATE INDEX IF NOT EXISTS idx_addresses_company_id ON addresses(company_id);
CREATE INDEX IF NOT EXISTS idx_addresses_city ON addresses(city);
CREATE INDEX IF NOT EXISTS idx_addresses_postal_code ON addresses(postal_code);
CREATE INDEX IF NOT EXISTS idx_addresses_voivodeship ON addresses(voivodeship);


-- ------------------------------------------------------------------------------
-- 3. COMPANY_INDUSTRIES (Kody branżowe - PKD w PL, CZ-NACE, SK-NACE, CAEN w RO)
-- Wszystkie oparte o europejski standard NACE Rev. 2!
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS company_industries (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    code VARCHAR(50) NOT NULL,                       -- np. '62.01.Z' lub '62.01'
    code_type VARCHAR(50) NOT NULL DEFAULT 'PKD',    -- 'PKD', 'CZ_NACE', 'SK_NACE', 'CAEN', 'NACE'
    is_main BOOLEAN NOT NULL DEFAULT FALSE,          -- Czy to przeważająca działalność
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_company_industry_code UNIQUE (company_id, code)
);

CREATE INDEX IF NOT EXISTS idx_company_industries_company_id ON company_industries(company_id);
CREATE INDEX IF NOT EXISTS idx_company_industries_code ON company_industries(code);
CREATE INDEX IF NOT EXISTS idx_company_industries_code_comp ON company_industries(code, company_id);
CREATE INDEX IF NOT EXISTS idx_company_industries_main ON company_industries(company_id, is_main);


-- ------------------------------------------------------------------------------
-- 3b. PKD_CODES (Słownik Polskiej Klasyfikacji Działalności GUS PKD 2007 / NACE Rev. 2)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pkd_codes (
    code VARCHAR(50) PRIMARY KEY,
    description TEXT NOT NULL,
    section VARCHAR(10),
    section_name TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_pkd_codes_code ON pkd_codes(code);


-- ------------------------------------------------------------------------------
-- 4. COMPANY_VAT_ENRICHMENT (Weryfikacja na Białej Liście VAT - Ministerstwo Finansów)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS company_vat_enrichment (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    nip VARCHAR(20) NOT NULL,
    vat_status VARCHAR(50) NOT NULL,                 -- 'ACTIVE' (Czynny), 'EXEMPT' (Zwolniony), 'NOT_REGISTERED' (Niezarejestrowany)
    is_vat_active BOOLEAN NOT NULL DEFAULT FALSE,     -- Czy czynny podatnik VAT
    bank_accounts TEXT[],                             -- Tablica zgłoszonych rachunków bankowych (IBAN)
    has_virtual_accounts BOOLEAN DEFAULT FALSE,
    registration_legal_date DATE,
    removal_date DATE,
    restoration_date DATE,
    request_id VARCHAR(100),                          -- Identyfikator zapytania z MF (dowód sprawdzenia)
    raw_data JSONB,                                   -- Oryginalna odpowiedź z API MF
    checked_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_company_vat UNIQUE (company_id)
);

CREATE INDEX IF NOT EXISTS idx_company_vat_nip ON company_vat_enrichment(nip);
CREATE INDEX IF NOT EXISTS idx_company_vat_status ON company_vat_enrichment(vat_status);
CREATE INDEX IF NOT EXISTS idx_company_vat_checked_at ON company_vat_enrichment(checked_at);
CREATE INDEX IF NOT EXISTS idx_company_vat_is_active ON company_vat_enrichment(is_vat_active);


-- ------------------------------------------------------------------------------
-- 5. SYNC_LOGS & STATE (Śledzenie synchronizacji przyrostowej dla każdego kraju)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sync_logs (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    country_code VARCHAR(10) NOT NULL DEFAULT 'PL',  -- 'PL', 'CZ', 'SK', 'RO'
    source VARCHAR(50) NOT NULL,                     -- 'CEIDG', 'KRS', 'ARES', 'MF_VAT', etc.
    sync_type VARCHAR(50) NOT NULL DEFAULT 'INCREMENTAL', -- 'INCREMENTAL', 'FULL', 'ENRICHMENT'
    status VARCHAR(50) NOT NULL DEFAULT 'IN_PROGRESS',    -- 'IN_PROGRESS', 'SUCCESS', 'FAILED'
    date_from DATE,                                  -- Zakres synchronizacji
    date_to DATE,
    page_last_processed INT DEFAULT 1,
    records_fetched INT DEFAULT 0,
    records_upserted INT DEFAULT 0,
    error_message TEXT,
    started_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMP WITH TIME ZONE
);

CREATE INDEX IF NOT EXISTS idx_sync_logs_country_source ON sync_logs(country_code, source, status);

CREATE TABLE IF NOT EXISTS sync_failed_items (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    country_code VARCHAR(10) NOT NULL DEFAULT 'PL',  -- 'PL', 'CZ', 'SK', 'RO'
    source VARCHAR(50) NOT NULL,                     -- 'CEIDG', 'KRS', 'ARES', 'MF_VAT', etc.
    item_id VARCHAR(100) NOT NULL,                   -- e.g. KRS number or CEIDG ID
    status VARCHAR(50) NOT NULL DEFAULT 'PENDING',   -- 'PENDING', 'RESOLVED', 'ABANDONED'
    attempts INT NOT NULL DEFAULT 1,
    max_attempts INT NOT NULL DEFAULT 5,
    error_message TEXT,
    next_retry_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    resolved_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT uq_sync_failed_items_source_item UNIQUE (country_code, source, item_id)
);

CREATE INDEX IF NOT EXISTS idx_sync_failed_items_pending ON sync_failed_items(country_code, source, status, next_retry_at) WHERE status = 'PENDING';


-- ------------------------------------------------------------------------------
-- 6. USERS & SESSIONS (Konta użytkowników, role, Trial i sesje JWT)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    email VARCHAR(255) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    full_name VARCHAR(255) NOT NULL,
    company_name VARCHAR(255),
    tier VARCHAR(50) NOT NULL DEFAULT 'TRIAL',         -- 'TRIAL', 'BASIC', 'PRO', 'ENTERPRISE'
    trial_ends_at TIMESTAMP WITH TIME ZONE,            -- Data wygaśnięcia 7-dniowego okresu próbnego
    exports_count INT NOT NULL DEFAULT 0,              -- Liczba pobranych leadów w bieżącym okresie
    stripe_customer_id VARCHAR(100),
    stripe_subscription_id VARCHAR(100),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE INDEX IF NOT EXISTS idx_users_tier ON users(tier);
CREATE INDEX IF NOT EXISTS idx_users_stripe_cust ON users(stripe_customer_id);

CREATE TABLE IF NOT EXISTS refresh_tokens (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_refresh_tokens_user ON refresh_tokens(user_id);
CREATE INDEX IF NOT EXISTS idx_refresh_tokens_hash ON refresh_tokens(token_hash);


-- ------------------------------------------------------------------------------
-- 7. API_KEYS & USAGE (Uwierzytelnianie klientów zewnętrznych, plany i limity)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS api_keys (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID REFERENCES users(id) ON DELETE CASCADE, -- Właściciel klucza
    name VARCHAR(100) NOT NULL,                        -- Nazwa klucza np. "POS System Kraków", "Test Client"
    prefix VARCHAR(20) NOT NULL,                       -- Widoczny prefiks np. "dam_live_8f9a"
    key_hash VARCHAR(64) NOT NULL UNIQUE,              -- Kryptograficzny skrót SHA-256
    tier VARCHAR(50) NOT NULL DEFAULT 'PRO',           -- 'TRIAL', 'BASIC', 'PRO', 'ENTERPRISE', 'PARTNER'
    rate_limit_per_minute INT NOT NULL DEFAULT 120,    -- Maksymalna liczba zapytań na minutę
    monthly_quota INT DEFAULT 5000,                    -- Miesięczny limit pobranych rekordów (NULL = bez limitu)
    is_active BOOLEAN NOT NULL DEFAULT TRUE,           -- Czy klucz jest aktywny
    expires_at TIMESTAMP WITH TIME ZONE,               -- Data wygaśnięcia (np. koniec okresu Trial)
    last_used_at TIMESTAMP WITH TIME ZONE,             -- Ostatnie użycie
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES users(id) ON DELETE CASCADE;

CREATE INDEX IF NOT EXISTS idx_api_keys_hash ON api_keys(key_hash) WHERE is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_api_keys_prefix ON api_keys(prefix);
CREATE INDEX IF NOT EXISTS idx_api_keys_user_id ON api_keys(user_id);

CREATE TABLE IF NOT EXISTS api_usage_logs (
    id BIGSERIAL PRIMARY KEY,
    api_key_id UUID REFERENCES api_keys(id) ON DELETE CASCADE,
    endpoint VARCHAR(255) NOT NULL,
    method VARCHAR(10) NOT NULL,
    status_code INT NOT NULL,
    ip_address VARCHAR(45),
    response_time_ms FLOAT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_api_usage_key_date ON api_usage_logs(api_key_id, created_at);


-- ------------------------------------------------------------------------------
-- 7. WEBHOOKS & LIVE DISPATCH (Automatyczne powiadomienia w czasie rzeczywistym)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS webhooks (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    api_key_id UUID NOT NULL REFERENCES api_keys(id) ON DELETE CASCADE,
    user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    name VARCHAR(100) NOT NULL,                        -- Nazwa integracji np. "HubSpot CRM Prod"
    url VARCHAR(500) NOT NULL,                         -- Zewnętrzny endpoint HTTPS klienta
    secret VARCHAR(64) NOT NULL,                       -- Sekretny klucz do generowania podpisu HMAC-SHA256
    events TEXT[] NOT NULL DEFAULT ARRAY['company.created'], -- Tablica subskrybowanych zdarzeń
    filter_pkd TEXT[],                                 -- Opcjonalny filtr kodów PKD
    filter_voivodeship VARCHAR(100),                   -- Opcjonalny filtr województwa
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

ALTER TABLE webhooks ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES users(id) ON DELETE CASCADE;

CREATE INDEX IF NOT EXISTS idx_webhooks_api_key ON webhooks(api_key_id);
CREATE INDEX IF NOT EXISTS idx_webhooks_user_id ON webhooks(user_id);
CREATE INDEX IF NOT EXISTS idx_webhooks_active ON webhooks(is_active) WHERE is_active = TRUE;

CREATE TABLE IF NOT EXISTS webhook_deliveries (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    webhook_id UUID NOT NULL REFERENCES webhooks(id) ON DELETE CASCADE,
    event_type VARCHAR(50) NOT NULL,                   -- 'company.created', 'company.updated'
    payload JSONB NOT NULL,                            -- Pełna treść zdarzenia
    status VARCHAR(50) NOT NULL DEFAULT 'PENDING',     -- 'SUCCESS', 'PENDING', 'FAILED'
    status_code INT,                                   -- Kod odpowiedzi HTTP (np. 200, 500)
    response_body TEXT,                                -- Odpowiedź z serwera klienta (skrócona)
    attempts INT NOT NULL DEFAULT 1,                   -- Liczba wykonanych prób
    max_attempts INT NOT NULL DEFAULT 3,               -- Maksymalna liczba prób (exponential backoff)
    next_retry_at TIMESTAMP WITH TIME ZONE,            -- Czas kolejnej próby w razie błędu
    error_message TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    delivered_at TIMESTAMP WITH TIME ZONE
);

CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_webhook ON webhook_deliveries(webhook_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_pending ON webhook_deliveries(status, next_retry_at) WHERE status = 'PENDING';
CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_retry ON webhook_deliveries(status, next_retry_at, attempts) WHERE attempts < max_attempts;



-- ------------------------------------------------------------------------------
-- 8. SUPPORT TICKETS (Zgłoszenia obsługi klienta i Helpdesk)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS support_tickets (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    ticket_number SERIAL UNIQUE,
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    email VARCHAR(255) NOT NULL,
    full_name VARCHAR(255),
    subject VARCHAR(255) NOT NULL,
    message TEXT NOT NULL,
    status VARCHAR(50) NOT NULL DEFAULT 'NEW',       -- 'NEW', 'IN_PROGRESS', 'RESOLVED', 'CLOSED'
    priority VARCHAR(50) NOT NULL DEFAULT 'NORMAL',  -- 'LOW', 'NORMAL', 'HIGH', 'URGENT'
    source VARCHAR(50) NOT NULL DEFAULT 'AI_CHAT',   -- 'AI_CHAT', 'CONTACT_FORM', 'EMAIL'
    assigned_to VARCHAR(255),
    ai_summary TEXT,
    ai_suggested_reply TEXT,
    staff_reply TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    resolved_at TIMESTAMP WITH TIME ZONE
);

ALTER TABLE users ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS marketing_opt_in BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS preferred_language VARCHAR(5) NOT NULL DEFAULT 'pl';
ALTER TABLE users ADD COLUMN IF NOT EXISTS unsubscribed_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS trial_warning_sent_at TIMESTAMP WITH TIME ZONE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS trial_expired_sent_at TIMESTAMP WITH TIME ZONE;

CREATE INDEX IF NOT EXISTS idx_support_tickets_status ON support_tickets(status);
CREATE INDEX IF NOT EXISTS idx_support_tickets_email ON support_tickets(email);
CREATE INDEX IF NOT EXISTS idx_support_tickets_user ON support_tickets(user_id);
CREATE INDEX IF NOT EXISTS idx_support_tickets_created ON support_tickets(created_at DESC);


-- ------------------------------------------------------------------------------
-- 9. NEWSLETTER SUBSCRIBERS (Zapisani na cotygodniowe raporty i lead digest)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS newsletter_subscribers (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    email VARCHAR(255) NOT NULL UNIQUE,
    source VARCHAR(50) NOT NULL DEFAULT 'LANDING_PAGE', -- 'LANDING_PAGE', 'FOOTER', 'BLOG', 'API'
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    unsubscribed_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_newsletter_email ON newsletter_subscribers(email);
CREATE INDEX IF NOT EXISTS idx_newsletter_active ON newsletter_subscribers(is_active) WHERE is_active = TRUE;


-- ------------------------------------------------------------------------------
-- 10. DATA ENRICHMENT: COMPANY CONTACTS, SOCIALS & ENRICHMENT STATE
-- ------------------------------------------------------------------------------

-- 10.1 Multi-contact table (1:N with companies - phones, mobiles, emails, websites)
CREATE TABLE IF NOT EXISTS company_contacts (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    contact_type VARCHAR(20) NOT NULL,                  -- 'EMAIL', 'PHONE', 'MOBILE', 'WEBSITE', 'WHATSAPP'
    value VARCHAR(255) NOT NULL,
    label VARCHAR(100),                                 -- 'Główny / Biuro', 'Zarząd / Właściciel', 'Sprzedaż', 'Centrala', 'Rekrutacja'
    source VARCHAR(50) NOT NULL,                        -- 'REGISTER', 'WEBSITE_CRAWLER', 'GOOGLE_MAPS', 'DNS_WHOIS', 'DECISION_MAKER_MATCH'
    is_verified BOOLEAN NOT NULL DEFAULT FALSE,
    is_primary BOOLEAN NOT NULL DEFAULT FALSE,
    is_custom_domain BOOLEAN NOT NULL DEFAULT TRUE,     -- TRUE dla @firma.pl, FALSE dla @gmail.com / @wp.pl
    confidence_score NUMERIC(3, 2) NOT NULL DEFAULT 1.00, -- 0.00 do 1.00
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_company_contact UNIQUE (company_id, contact_type, value)
);

CREATE INDEX IF NOT EXISTS idx_company_contacts_company_id ON company_contacts(company_id);
CREATE INDEX IF NOT EXISTS idx_company_contacts_type ON company_contacts(contact_type);
CREATE INDEX IF NOT EXISTS idx_company_contacts_type_company ON company_contacts(contact_type, company_id);
CREATE INDEX IF NOT EXISTS idx_company_contacts_websites ON company_contacts(company_id) WHERE contact_type = 'WEBSITE';
CREATE INDEX IF NOT EXISTS idx_company_contacts_emails ON company_contacts(company_id) WHERE contact_type = 'EMAIL';
CREATE INDEX IF NOT EXISTS idx_company_contacts_phones ON company_contacts(company_id) WHERE contact_type IN ('PHONE', 'MOBILE');
CREATE INDEX IF NOT EXISTS idx_company_contacts_value ON company_contacts(value);
CREATE INDEX IF NOT EXISTS idx_company_contacts_primary ON company_contacts(company_id, is_primary) WHERE is_primary = TRUE;
CREATE INDEX IF NOT EXISTS idx_company_contacts_custom_domain ON company_contacts(is_custom_domain) WHERE contact_type = 'EMAIL';

-- 10.2 Social media profiles & developer links
CREATE TABLE IF NOT EXISTS company_socials (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    platform VARCHAR(30) NOT NULL,                      -- 'LINKEDIN', 'FACEBOOK', 'INSTAGRAM', 'TWITTER', 'YOUTUBE', 'TIKTOK', 'GITHUB'
    profile_url VARCHAR(500) NOT NULL,
    handle VARCHAR(100),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT uq_company_social UNIQUE (company_id, platform, profile_url)
);

CREATE INDEX IF NOT EXISTS idx_company_socials_company_id ON company_socials(company_id);
CREATE INDEX IF NOT EXISTS idx_company_socials_platform ON company_socials(platform);

-- 10.3 Company Enrichment Tracking & Metadata State
CREATE TABLE IF NOT EXISTS company_enrichment_state (
    company_id UUID PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE,
    status VARCHAR(50) NOT NULL DEFAULT 'PENDING',      -- 'PENDING', 'IN_PROGRESS', 'ENRICHED', 'NOT_FOUND', 'FAILED'
    discovered_domain VARCHAR(255),
    discovered_website VARCHAR(500),
    emails_count INT NOT NULL DEFAULT 0,
    phones_count INT NOT NULL DEFAULT 0,
    socials_count INT NOT NULL DEFAULT 0,
    error_reason TEXT,
    last_enriched_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_enrichment_state_status ON company_enrichment_state(status);
CREATE INDEX IF NOT EXISTS idx_enrichment_state_last_enriched ON company_enrichment_state(last_enriched_at);


-- ------------------------------------------------------------------------------
-- 11. USER_LEAD_ALERTS (Zapisane filtry wyszukiwania i codzienne alerty e-mail)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS user_lead_alerts (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,                         -- Nazwa alertu np. "Nowe Software House'y Mazowsze"
    filters JSONB NOT NULL DEFAULT '{}'::jsonb,         -- Zapisane parametry wyszukiwania (voivodeship, pkd, has_phone, has_email, has_website, custom_domain_only, legal_form)
    frequency VARCHAR(50) NOT NULL DEFAULT 'DAILY',     -- 'DAILY' (codziennie o 08:00), 'WEEKLY' (poniedziałki)
    is_active BOOLEAN NOT NULL DEFAULT TRUE,            -- Czy alert jest aktywny
    last_sent_at TIMESTAMP WITH TIME ZONE,              -- Czas ostatniego wysłania maila
    last_lead_count INT DEFAULT 0,                      -- Liczba leadów przesłanych w ostatnim raporcie
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_user_lead_alerts_user ON user_lead_alerts(user_id);
CREATE INDEX IF NOT EXISTS idx_user_lead_alerts_active ON user_lead_alerts(is_active, frequency) WHERE is_active = TRUE;


