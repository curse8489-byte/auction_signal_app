-- ============================================================================
-- Commercial PostgreSQL 15+ Production Schema for auction_signal_app
-- Covers: properties (75 columns + composite/GIN indexes), users (scrypt auth),
--         subscriptions (Phase-3 payment ready), app_settings
-- ============================================================================

CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS users (
    id              BIGSERIAL PRIMARY KEY,
    email           VARCHAR(160) NOT NULL UNIQUE,
    password_hash   TEXT NOT NULL,
    display_name    VARCHAR(80) NOT NULL DEFAULT '',
    role            VARCHAR(20) NOT NULL DEFAULT 'user',
    plan            VARCHAR(20) NOT NULL DEFAULT 'free',
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_login_at   TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS subscriptions (
    id              BIGSERIAL PRIMARY KEY,
    user_id         BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider        VARCHAR(40) NOT NULL DEFAULT 'portone',
    plan_code       VARCHAR(40) NOT NULL DEFAULT 'pro_monthly',
    status          VARCHAR(30) NOT NULL DEFAULT 'active',
    amount_krw      INTEGER NOT NULL DEFAULT 0,
    started_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at      TIMESTAMPTZ,
    pg_tx_id        VARCHAR(120),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_subscriptions_user_status ON subscriptions(user_id, status);

CREATE TABLE IF NOT EXISTS properties (
    id                      BIGSERIAL PRIMARY KEY,
    case_number             TEXT NOT NULL UNIQUE,
    source                  VARCHAR(40) NOT NULL DEFAULT '대법원경매',
    title                   TEXT NOT NULL DEFAULT '',
    region                  VARCHAR(40) NOT NULL DEFAULT '',
    address                 TEXT NOT NULL DEFAULT '',
    property_type           VARCHAR(60) NOT NULL DEFAULT '',
    appraisal_price         BIGINT NOT NULL DEFAULT 0,
    min_price               BIGINT NOT NULL DEFAULT 0,
    fail_count              INTEGER NOT NULL DEFAULT 0,
    special_rights          JSONB NOT NULL DEFAULT '[]'::jsonb,
    signal_grade            VARCHAR(16) NOT NULL DEFAULT '미분석',
    signal_score            INTEGER NOT NULL DEFAULT 0,
    signal_summary          TEXT NOT NULL DEFAULT '',
    signal_reasons          JSONB NOT NULL DEFAULT '[]'::jsonb,
    precedents              JSONB NOT NULL DEFAULT '[]'::jsonb,
    ordinance_query         TEXT NOT NULL DEFAULT '',
    ordinance_url           TEXT NOT NULL DEFAULT '',
    checklist               JSONB NOT NULL DEFAULT '[]'::jsonb,
    raw_text                TEXT NOT NULL DEFAULT '',
    analysis_engine         VARCHAR(30) NOT NULL DEFAULT 'rule',
    source_file             TEXT NOT NULL DEFAULT '',
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    court_name              TEXT NOT NULL DEFAULT '',
    sale_date               VARCHAR(20) NOT NULL DEFAULT '',
    land_area_m2            DOUBLE PRECISION NOT NULL DEFAULT 0,
    building_area_m2        DOUBLE PRECISION NOT NULL DEFAULT 0,
    status                  VARCHAR(60) NOT NULL DEFAULT '진행중',
    farmland_cert_required  SMALLINT NOT NULL DEFAULT -1,
    has_road_access         SMALLINT NOT NULL DEFAULT -1,
    is_share                SMALLINT NOT NULL DEFAULT 0,
    is_favorite             SMALLINT NOT NULL DEFAULT 0,
    view_count              INTEGER NOT NULL DEFAULT 0,
    attribute_tags          JSONB NOT NULL DEFAULT '[]'::jsonb,
    lat                     DOUBLE PRECISION,
    lng                     DOUBLE PRECISION,
    appraisal_date          VARCHAR(20) NOT NULL DEFAULT '',
    deposit_rate            INTEGER NOT NULL DEFAULT 10,
    occupancy_note          TEXT NOT NULL DEFAULT '',
    photos                  JSONB NOT NULL DEFAULT '[]'::jsonb,
    documents               JSONB NOT NULL DEFAULT '[]'::jsonb,
    pnu                     VARCHAR(30) NOT NULL DEFAULT '',
    redev_zone_id           VARCHAR(60) NOT NULL DEFAULT '',
    redev_zone_name         TEXT NOT NULL DEFAULT '',
    redev_project_type      VARCHAR(40) NOT NULL DEFAULT '',
    redev_stage             VARCHAR(40) NOT NULL DEFAULT '',
    registry_analysis       JSONB NOT NULL DEFAULT '{}'::jsonb,
    road_status             VARCHAR(40) NOT NULL DEFAULT '',
    road_side_raw           TEXT NOT NULL DEFAULT '',
    asset_category          VARCHAR(40) NOT NULL DEFAULT '부동산',
    notice_url              TEXT NOT NULL DEFAULT '',
    merged_sources          JSONB NOT NULL DEFAULT '[]'::jsonb,
    court_meta_json         JSONB NOT NULL DEFAULT '{}'::jsonb,
    coord_verified          SMALLINT NOT NULL DEFAULT 0,
    court_docs_synced_at    VARCHAR(40) NOT NULL DEFAULT '',
    last_seen_at            VARCHAR(40) NOT NULL DEFAULT '',
    bid_close_at            VARCHAR(40) NOT NULL DEFAULT '',
    live_verified_at        VARCHAR(40) NOT NULL DEFAULT '',
    winning_bid_price       BIGINT NOT NULL DEFAULT 0,
    winning_bid_rate        DOUBLE PRECISION NOT NULL DEFAULT 0,
    bidder_count            INTEGER NOT NULL DEFAULT 0,
    closed_date             VARCHAR(20) NOT NULL DEFAULT '',
    closed_reason           TEXT NOT NULL DEFAULT '',
    prpos_area              TEXT NOT NULL DEFAULT '',
    land_use_zones          JSONB NOT NULL DEFAULT '[]'::jsonb,
    land_use_checked        SMALLINT NOT NULL DEFAULT 0,
    share_checked           SMALLINT NOT NULL DEFAULT 0,
    share_evidence          TEXT NOT NULL DEFAULT '',
    topo_height             VARCHAR(40) NOT NULL DEFAULT '',
    topo_shape              VARCHAR(40) NOT NULL DEFAULT '',
    land_use_sittn          VARCHAR(60) NOT NULL DEFAULT '',
    slope_deg               DOUBLE PRECISION,
    elevation_m             DOUBLE PRECISION,
    terrain_checked         SMALLINT NOT NULL DEFAULT 0
);

-- High-performance commercial composite & trigram indexes
CREATE INDEX IF NOT EXISTS idx_pg_props_status_region_grade ON properties(status, region, signal_grade, min_price);
CREATE INDEX IF NOT EXISTS idx_pg_props_sale_date ON properties(sale_date);
CREATE INDEX IF NOT EXISTS idx_pg_props_source_status ON properties(source, status);
CREATE INDEX IF NOT EXISTS idx_pg_props_coords ON properties(lat, lng) WHERE lat IS NOT NULL AND lng IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_pg_props_address_trgm ON properties USING GIN (address gin_trgm_ops);
CREATE INDEX IF NOT EXISTS idx_pg_props_special_rights_gin ON properties USING GIN (special_rights);

CREATE TABLE IF NOT EXISTS app_settings (
    key         VARCHAR(120) PRIMARY KEY,
    value       TEXT NOT NULL DEFAULT '',
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
