-- ==============================================================================
-- DAMDATA DATABASE SCHEMA (PostgreSQL)
-- Universal CEE & European Schema (PL, CZ, SK, RO & future EU markets)
-- ==============================================================================

-- Enable UUID extension for unique primary keys
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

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
CREATE INDEX IF NOT EXISTS idx_company_industries_main ON company_industries(company_id, is_main);


-- ------------------------------------------------------------------------------
-- 4. SYNC_LOGS & STATE (Śledzenie synchronizacji przyrostowej dla każdego kraju)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sync_logs (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    country_code VARCHAR(10) NOT NULL DEFAULT 'PL',  -- 'PL', 'CZ', 'SK', 'RO'
    source VARCHAR(50) NOT NULL,                     -- 'CEIDG', 'KRS', 'ARES', etc.
    sync_type VARCHAR(50) NOT NULL DEFAULT 'INCREMENTAL', -- 'INCREMENTAL', 'FULL'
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
