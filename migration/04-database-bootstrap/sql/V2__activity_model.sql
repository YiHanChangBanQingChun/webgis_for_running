-- 阶段 02 的业务表模型：活动、来源、逐点轨迹与导入批次。
-- 阶段 04 的 V1 只建了 migration_probe 测试表；阶段 05 导入器需要正式表，故在此补 V2。
-- 高程只放普通数值列，不写入 geometry Z；无坐标 record 仍保留传感器行，geom 为 NULL。
-- 逐点唯一键用 (activity_id, sequence_no)，不用可能出现重复的时间戳。

BEGIN;

CREATE TABLE IF NOT EXISTS webgis.activities (
    id                     BIGSERIAL PRIMARY KEY,
    activity_key           TEXT NOT NULL UNIQUE,          -- FIT 活动 ID（字符串），页面 API 用它查询
    source                 TEXT NOT NULL DEFAULT 'fit',
    source_activity_id     TEXT NOT NULL,
    sport_type             TEXT,                          -- 保留原始 sport 值，包括未知数字代码
    sub_sport              TEXT,
    started_at             TIMESTAMPTZ,                   -- FIT date_time，UTC
    activity_date          DATE,                          -- 中国日期，供日历/统计使用
    timezone_evidence      TEXT,
    elapsed_seconds        DOUBLE PRECISION,
    timer_seconds          DOUBLE PRECISION,
    distance_m             DOUBLE PRECISION,
    has_gps                BOOLEAN NOT NULL DEFAULT FALSE,
    training_included      BOOLEAN NOT NULL DEFAULT FALSE, -- 正式跑步统计口径
    training_excluded      BOOLEAN NOT NULL DEFAULT FALSE, -- 人工确认排除
    user_note              TEXT,
    average_heart_rate_bpm DOUBLE PRECISION,
    max_heart_rate_bpm     DOUBLE PRECISION,
    average_speed_mps      DOUBLE PRECISION,
    total_ascent_m         DOUBLE PRECISION,
    total_descent_m        DOUBLE PRECISION,
    calories               DOUBLE PRECISION,
    record_count           INTEGER NOT NULL DEFAULT 0,
    parse_status           TEXT,
    parse_error            TEXT,
    full_data_path         TEXT,                          -- 回退归档引用，不把 FIT 复制进数据库
    track_path             TEXT,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_activities_date ON webgis.activities (activity_date);
CREATE INDEX IF NOT EXISTS idx_activities_sport ON webgis.activities (sport_type);

CREATE TABLE IF NOT EXISTS webgis.import_runs (
    id                   BIGSERIAL PRIMARY KEY,
    started_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at          TIMESTAMPTZ,
    source_label         TEXT NOT NULL,      -- 相对/脱敏来源标识，不写个人绝对路径
    source_manifest_hash TEXT NOT NULL,      -- 本次 FIT 文件清单摘要
    parser_version       TEXT NOT NULL,
    status               TEXT NOT NULL CHECK (status IN ('running', 'succeeded', 'failed')),
    dry_run              BOOLEAN NOT NULL DEFAULT FALSE,
    activity_count       INTEGER NOT NULL DEFAULT 0,
    point_count          INTEGER NOT NULL DEFAULT 0,
    error_count          INTEGER NOT NULL DEFAULT 0,
    validated_at         TIMESTAMPTZ,        -- 阶段 06 质量验证通过后填写
    message              JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS webgis.activity_sources (
    id                 BIGSERIAL PRIMARY KEY,
    activity_id        BIGINT NOT NULL REFERENCES webgis.activities (id) ON DELETE CASCADE,
    import_run_id      BIGINT REFERENCES webgis.import_runs (id) ON DELETE SET NULL,
    source             TEXT NOT NULL,
    source_activity_id TEXT NOT NULL,
    file_sha256        TEXT NOT NULL,
    source_path_label  TEXT NOT NULL,
    source_bytes       BIGINT,
    parser_status      TEXT,
    parser_name        TEXT,
    imported_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source, source_activity_id)
);

CREATE INDEX IF NOT EXISTS idx_activity_sources_activity ON webgis.activity_sources (activity_id);

CREATE TABLE IF NOT EXISTS webgis.track_points (
    activity_id          BIGINT NOT NULL REFERENCES webgis.activities (id) ON DELETE CASCADE,
    sequence_no          INTEGER NOT NULL,  -- FIT record 在归档中的顺序，从 1 开始
    recorded_at          TIMESTAMPTZ,
    geom                 geometry(Point, 4326),  -- 可空；无坐标 record 保留传感器值
    distance_m           DOUBLE PRECISION,
    heart_rate_bpm       DOUBLE PRECISION,
    altitude_m           DOUBLE PRECISION,
    enhanced_altitude_m  DOUBLE PRECISION,
    speed_mps            DOUBLE PRECISION,
    enhanced_speed_mps   DOUBLE PRECISION,
    cadence_rpm          DOUBLE PRECISION,
    power_w              DOUBLE PRECISION,
    step_length_mm       DOUBLE PRECISION,  -- FIT 原始单位 mm，不换算以对齐页面 series
    PRIMARY KEY (activity_id, sequence_no)
);

CREATE INDEX IF NOT EXISTS idx_track_points_geom ON webgis.track_points USING GIST (geom);

-- 导入暂存：先 COPY 到这里校验，再在事务内写入正式表；UNLOGGED 表示不进 WAL，重启后可丢弃。
CREATE UNLOGGED TABLE IF NOT EXISTS webgis.import_staging_points (
    run_id               BIGINT NOT NULL,
    activity_key         TEXT NOT NULL,
    sequence_no          INTEGER NOT NULL,
    recorded_at          TIMESTAMPTZ,
    lon                  DOUBLE PRECISION,
    lat                  DOUBLE PRECISION,
    distance_m           DOUBLE PRECISION,
    heart_rate_bpm       DOUBLE PRECISION,
    altitude_m           DOUBLE PRECISION,
    enhanced_altitude_m  DOUBLE PRECISION,
    speed_mps            DOUBLE PRECISION,
    enhanced_speed_mps   DOUBLE PRECISION,
    cadence_rpm          DOUBLE PRECISION,
    power_w              DOUBLE PRECISION,
    step_length_mm       DOUBLE PRECISION,
    rejected_reason      TEXT
);

CREATE INDEX IF NOT EXISTS idx_staging_run_activity
    ON webgis.import_staging_points (run_id, activity_key, sequence_no);

COMMIT;
