"""FIT 归档 → PostGIS 的离线导入逻辑。

职责边界：
- 输入只读 data/processed 下的 .full.json 归档与派生摘要，不重新解析原始 FIT。
- 本模块不负责解析 FIT、不修改 JSON/GeoJSON，也不在 Web 请求路径中被调用。
- 使用 psycopg 3；逐点通过 COPY 写入 staging，校验后在一个事务内 upsert 正式表。

单位与坐标：
- distance_m / heart_rate_bpm / altitude_m / speed_mps / cadence_rpm 取 FIT 原值，单位见归档 metadata。
- step_length_mm 是 FIT 原始 mm，保持原值以对齐页面 series。
- position_lat/long 是 semicircles，除以 2**31/180 转为度；X=经度、Y=纬度，SRID 4326。
- 缺失指标存 NULL，不伪造 0；无坐标 record 保留行，geom 为 NULL。
"""

from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

import psycopg

from .derive import CN, activity_summary, timestamp_with_evidence

SEMICIRCLES_PER_DEGREE = 2**31 / 180
SOURCE_NAME = "fit"
PARSER_VERSION = "fit-archive-schema-1"
POINT_COLUMNS = (
    "sequence_no",
    "recorded_at",
    "lon",
    "lat",
    "distance_m",
    "heart_rate_bpm",
    "altitude_m",
    "enhanced_altitude_m",
    "speed_mps",
    "enhanced_speed_mps",
    "cadence_rpm",
    "power_w",
    "step_length_mm",
)


@dataclass
class Counters:
    """导入统计；所有计数都不含完整轨迹，可直接打印。"""

    source_files: int = 0
    activities_seen: int = 0
    activities_inserted: int = 0
    activities_updated: int = 0
    activities_unchanged: int = 0
    points_seen: int = 0
    points_inserted: int = 0
    null_metrics: Counter[str] = field(default_factory=Counter)
    rejected: Counter[str] = field(default_factory=Counter)

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_files": self.source_files,
            "activities_seen": self.activities_seen,
            "activities_inserted": self.activities_inserted,
            "activities_updated": self.activities_updated,
            "activities_unchanged": self.activities_unchanged,
            "points_seen": self.points_seen,
            "points_inserted": self.points_inserted,
            "null_metrics": dict(sorted(self.null_metrics.items())),
            "rejected": dict(sorted(self.rejected.items())),
        }


def read_env_file(path: Path) -> dict[str, str]:
    """读取本机未跟踪的 KEY=VALUE 环境文件；不回显内容。"""
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def connection_settings(env_file: Path, host: str | None = None, port: int | None = None) -> dict[str, Any]:
    """数据库连接只从环境文件或进程环境变量读取，密码不作为命令行参数。"""
    values = read_env_file(env_file) if env_file.is_file() else {}
    settings: dict[str, Any] = {
        "host": host or os.environ.get("PGHOST") or values.get("PGHOST") or "127.0.0.1",
        "port": port or int(os.environ.get("PGPORT") or values.get("PGPORT") or "15432"),
        "dbname": os.environ.get("PGDATABASE") or values.get("POSTGRES_DBNAME") or "running_webgis",
        "user": os.environ.get("PGUSER") or values.get("POSTGRES_USER") or "webgis_admin",
        "password": os.environ.get("PGPASSWORD") or values.get("POSTGRES_PASS") or "",
        "connect_timeout": 5,
    }
    if not settings["password"]:
        raise ValueError(f"缺少数据库密码：请在 {env_file} 或 PGPASSWORD 环境变量中提供。")
    return settings


def manifest_hash(fit_files: list[Path]) -> str:
    """用文件名与 SHA-256 生成来源清单摘要；不保存个人绝对路径。"""
    digest = hashlib.sha256()
    for path in fit_files:
        digest.update(path.name.encode("utf-8"))
        file_digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                file_digest.update(chunk)
        digest.update(file_digest.hexdigest().encode("ascii"))
    return digest.hexdigest()


def _number(value: Any) -> float | None:
    """归档中的数值；布尔、字符串 'unknown'、None 都视为缺失。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if number == number and abs(number) != float("inf") else None


def _timestamp(message: dict[str, Any], counters: Counters) -> str | None:
    """record.timestamp 的 UTC 处理：date_time 按 FIT 规范视为 UTC，未知时区不补造。"""
    text, evidence = timestamp_with_evidence(message, "timestamp")
    if not isinstance(text, str):
        counters.rejected["invalid_timestamp"] += 1
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        counters.rejected["invalid_timestamp"] += 1
        return None
    if parsed.tzinfo:
        return parsed.astimezone(timezone.utc).isoformat()
    if evidence == "fit_date_time_UTC":
        return parsed.replace(tzinfo=timezone.utc).isoformat()
    counters.rejected["unknown_timestamp_timezone"] += 1
    return None


def _position(record: dict[str, Any], message: dict[str, Any], counters: Counters) -> tuple[float | None, float | None]:
    """semicircle → [经度, 纬度]；越界或缺失视为无坐标，不生成虚构轨迹。"""
    lat = _number(record.get("position_lat"))
    lon = _number(record.get("position_long"))
    if lat is None or lon is None:
        return None, None
    longitude, latitude = lon / SEMICIRCLES_PER_DEGREE, lat / SEMICIRCLES_PER_DEGREE
    if not (-180 <= longitude <= 180 and -90 <= latitude <= 90):
        counters.rejected["out_of_range_coordinate"] += 1
        return None, None
    return longitude, latitude


# 数据库列名 → FIT record 字段名；null 统计按此映射读取原始字段。
FIELD_SOURCE = {
    "distance_m": "distance",
    "heart_rate_bpm": "heart_rate",
    "altitude_m": "altitude",
    "enhanced_altitude_m": "enhanced_altitude",
    "speed_mps": "speed",
    "enhanced_speed_mps": "enhanced_speed",
    "cadence_rpm": "cadence",
    "power_w": "power",
    "step_length_mm": "step_length",
}


def build_point_rows(messages: list[dict[str, Any]], counters: Counters) -> Iterator[tuple[Any, ...]]:
    """把每条 record 映射成 staging 行；序号按归档顺序，从 1 开始且不跳过无坐标点。"""
    sequence = 0
    for message in messages:
        if message.get("message_type") != "record":
            continue
        sequence += 1
        record = message.get("fields", {})
        counters.points_seen += 1
        for column, fit_field in FIELD_SOURCE.items():
            if _number(record.get(fit_field)) is None:
                counters.null_metrics[column] += 1
        lon, lat = _position(record, message, counters)
        yield (
            sequence,
            _timestamp(message, counters),
            lon,
            lat,
            _number(record.get("distance")),
            _number(record.get("heart_rate")),
            _number(record.get("altitude")),
            _number(record.get("enhanced_altitude")),
            _number(record.get("speed")),
            _number(record.get("enhanced_speed")),
            _number(record.get("cadence")),
            _number(record.get("power")),
            _number(record.get("step_length")),
        )


def load_archive(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as stream:
        return json.load(stream)


def activity_summary_from_archive(archive: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """摘要取 derive.activity_summary 的既有口径，再叠加人工标注。

    derive.build_derived_files 在写 activities.json 时还会计算 include_in_running_stats；
    这里复现同一口径，避免数据库与页面摘要不一致。
    """
    summary = activity_summary(archive)
    summary.update(overrides.get(str(summary["id"]), {}))
    summary["include_in_running_stats"] = (
        summary.get("sport") == "running" and not summary.get("training_excluded", False)
    )
    return summary


def load_overrides(data_dir: Path) -> dict[str, Any]:
    path = data_dir / "activity-overrides.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def candidate_activities(source_dir: Path, processed_dir: Path, limit: int | None) -> list[tuple[str, Path]]:
    """只导入本次导出中确有 FIT 的活动；归档缺失时不静默跳过，交由调用方报告。"""
    fit_ids = {path.stem for path in sorted(source_dir.glob("*.fit"))}
    full_dir = processed_dir / "activities"
    pairs: list[tuple[str, Path]] = []
    for activity_id in sorted(fit_ids):
        archive_path = full_dir / f"{activity_id}.full.json"
        if archive_path.is_file():
            pairs.append((activity_id, archive_path))
    if limit is not None:
        pairs = pairs[:limit]
    return pairs


def connect(settings: dict[str, Any]) -> psycopg.Connection:
    return psycopg.connect(**settings)


def register_run(conn: psycopg.Connection, settings: dict[str, Any], source_dir: Path,
                 dry_run: bool, manifest: str) -> int:
    """每个批次先写 import_runs；dry-run 不调用本函数。"""
    label = source_dir.name or str(source_dir)
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO webgis.import_runs
               (source_label, source_manifest_hash, parser_version, status, dry_run)
               VALUES (%s, %s, %s, 'running', %s) RETURNING id""",
            (label, manifest, PARSER_VERSION, dry_run),
        )
        run_id = int(cur.fetchone()[0])
    conn.commit()
    return run_id


def existing_source(conn: psycopg.Connection, activity_id: str) -> tuple[int | None, str | None, int | None]:
    """返回 (activity_pk, sha256, source_pk)，供幂等判定。"""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT a.id, s.file_sha256, s.id
               FROM webgis.activity_sources s
               JOIN webgis.activities a ON a.id = s.activity_id
               WHERE s.source = %s AND s.source_activity_id = %s""",
            (SOURCE_NAME, activity_id),
        )
        row = cur.fetchone()
    return (int(row[0]), str(row[1]), int(row[2])) if row else (None, None, None)


def stage_points(conn: psycopg.Connection, run_id: int, activity_id: str,
                 rows: Iterable[tuple[Any, ...]], counters: Counters) -> int:
    """COPY 到 staging；返回暂存行数。正式表在调用方事务内写入。"""
    columns = ", ".join(("run_id", "activity_key") + POINT_COLUMNS)
    written = 0
    with conn.cursor() as cur:
        with cur.copy(f"COPY webgis.import_staging_points ({columns}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row((run_id, activity_id) + row)
                written += 1
    conn.commit()
    return written


def staging_stats(conn: psycopg.Connection, run_id: int, activity_id: str) -> dict[str, int]:
    with conn.cursor() as cur:
        cur.execute(
            """SELECT count(*)::int,
                      count(*) FILTER (WHERE lon IS NOT NULL)::int,
                      min(sequence_no), max(sequence_no),
                      count(*) FILTER (WHERE rejected_reason IS NOT NULL)::int
               FROM webgis.import_staging_points
               WHERE run_id = %s AND activity_key = %s""",
            (run_id, activity_id),
        )
        total, geocoded, first, last, rejected = cur.fetchone()
    return {"total": total, "geocoded": geocoded, "first": first, "last": last, "rejected": rejected}


def promote_activity(conn: psycopg.Connection, run_id: int, activity_id: str,
                     summary: dict[str, Any], archive: dict[str, Any], replace_points: bool,
                     keep_staging: bool = False) -> tuple[bool, int]:
    """在单个事务内 upsert 活动与来源，并把 staging 校验通过的点写入正式表。"""
    source = archive["source"]
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO webgis.activities
                   (activity_key, source, source_activity_id, sport_type, sub_sport,
                    started_at, activity_date, timezone_evidence, elapsed_seconds,
                    timer_seconds, distance_m, has_gps, training_included,
                    training_excluded, user_note, average_heart_rate_bpm,
                    max_heart_rate_bpm, average_speed_mps, total_ascent_m,
                    total_descent_m, calories, record_count, parse_status,
                    parse_error, full_data_path, track_path, updated_at)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                           %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now())
                   ON CONFLICT (activity_key) DO UPDATE SET
                     sport_type = EXCLUDED.sport_type, sub_sport = EXCLUDED.sub_sport,
                     started_at = EXCLUDED.started_at, activity_date = EXCLUDED.activity_date,
                     timezone_evidence = EXCLUDED.timezone_evidence,
                     elapsed_seconds = EXCLUDED.elapsed_seconds,
                     timer_seconds = EXCLUDED.timer_seconds, distance_m = EXCLUDED.distance_m,
                     has_gps = EXCLUDED.has_gps, training_included = EXCLUDED.training_included,
                     training_excluded = EXCLUDED.training_excluded, user_note = EXCLUDED.user_note,
                     average_heart_rate_bpm = EXCLUDED.average_heart_rate_bpm,
                     max_heart_rate_bpm = EXCLUDED.max_heart_rate_bpm,
                     average_speed_mps = EXCLUDED.average_speed_mps,
                     total_ascent_m = EXCLUDED.total_ascent_m,
                     total_descent_m = EXCLUDED.total_descent_m, calories = EXCLUDED.calories,
                     record_count = EXCLUDED.record_count, parse_status = EXCLUDED.parse_status,
                     parse_error = EXCLUDED.parse_error, full_data_path = EXCLUDED.full_data_path,
                     track_path = EXCLUDED.track_path, updated_at = now()
                   RETURNING id""",
                (
                    activity_id, SOURCE_NAME, activity_id, summary.get("sport"), summary.get("sub_sport"),
                    summary.get("start_time"), summary.get("date"), summary.get("timezone_evidence"),
                    summary.get("elapsed_s"), summary.get("timer_s"), summary.get("distance_m"),
                    bool(summary.get("has_gps")), bool(summary.get("include_in_running_stats")),
                    bool(summary.get("training_excluded", False)), summary.get("user_note"),
                    summary.get("average_heart_rate"), summary.get("max_heart_rate"),
                    summary.get("average_speed_mps"), summary.get("total_ascent_m"),
                    summary.get("total_descent_m"), summary.get("calories"), summary.get("record_count"),
                    summary.get("parse_status"), summary.get("parse_error"),
                    summary.get("full_data_path"), summary.get("track_path"),
                ),
            )
            activity_pk = int(cur.fetchone()[0])
            cur.execute(
                """INSERT INTO webgis.activity_sources
                   (activity_id, import_run_id, source, source_activity_id, file_sha256,
                    source_path_label, source_bytes, parser_status, parser_name)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (source, source_activity_id) DO UPDATE SET
                     activity_id = EXCLUDED.activity_id, import_run_id = EXCLUDED.import_run_id,
                     file_sha256 = EXCLUDED.file_sha256,
                     source_path_label = EXCLUDED.source_path_label,
                     source_bytes = EXCLUDED.source_bytes,
                     parser_status = EXCLUDED.parser_status,
                     parser_name = EXCLUDED.parser_name""",
                (
                    activity_pk, run_id, SOURCE_NAME, activity_id, source["sha256"],
                    source["path"], source["bytes"], archive["parse"]["status"],
                    archive["parse"].get("parser", "fitparse"),
                ),
            )
            if replace_points:
                # SHA 变化时必须先删除旧点，避免追加造成混轨。
                cur.execute("DELETE FROM webgis.track_points WHERE activity_id = %s", (activity_pk,))
                cur.execute(
                    """INSERT INTO webgis.track_points
                       (activity_id, sequence_no, recorded_at, geom, distance_m,
                        heart_rate_bpm, altitude_m, enhanced_altitude_m, speed_mps,
                        enhanced_speed_mps, cadence_rpm, power_w, step_length_mm)
                       SELECT %s, sequence_no, recorded_at,
                              CASE WHEN lon IS NULL OR lat IS NULL THEN NULL
                                   ELSE ST_SetSRID(ST_MakePoint(lon, lat), 4326) END,
                              distance_m, heart_rate_bpm, altitude_m, enhanced_altitude_m,
                              speed_mps, enhanced_speed_mps, cadence_rpm, power_w, step_length_mm
                       FROM webgis.import_staging_points
                       WHERE run_id = %s AND activity_key = %s AND rejected_reason IS NULL
                       ORDER BY sequence_no""",
                    (activity_pk, run_id, activity_id),
                )
                inserted = cur.rowcount
            else:
                inserted = 0
            if not keep_staging:
                cur.execute(
                    "DELETE FROM webgis.import_staging_points WHERE run_id = %s AND activity_key = %s",
                    (run_id, activity_id),
                )
    return replace_points, inserted


def finish_run(conn: psycopg.Connection, run_id: int, counters: Counters,
               status: str, dry_run: bool) -> None:
    message = counters.as_dict()
    message["status"] = status
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE webgis.import_runs
               SET finished_at = now(), status = %s, activity_count = %s,
                   point_count = %s, error_count = %s, message = %s::jsonb
               WHERE id = %s""",
            (status, counters.activities_inserted + counters.activities_updated
             + counters.activities_unchanged, counters.points_inserted,
             counters.rejected["activity_failed"], json.dumps(message, ensure_ascii=False), run_id),
        )
    conn.commit()


def print_summary(run_id: int | str, counters: Counters, status: str,
                  source_dir: Path, dry_run: bool) -> None:
    """打印不含完整轨迹的审计报告。"""
    payload = {
        "import_run_id": run_id,
        "source": source_dir.name,
        "dry_run": dry_run,
        "status": status,
        **counters.as_dict(),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
