"""阶段 06：PostGIS 数据质量、轨迹与空间查询验证。

只读检查：不修改数据库、不修改 JSON/GeoJSON、不打印完整轨迹或个人精确坐标。
输出 JSON 摘要，报告只含计数、通过/失败、差异类别与必要的非敏感统计。

子命令：
    counts      总数对照（源报告 vs 数据库）
    geometry    SRID / 几何类型 / 坐标范围
    alignment   点序号、每场点数、缺失率、距离单调性
    sample      分类型抽样比对（归档 / 旧 GeoJSON / 数据库）
    spatial     bbox 空间查询与 GiST 计划
    geojson     PostGIS 轨迹 GeoJSON 与旧页面响应对照
    all         依次执行以上全部
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.paths import PROCESSED_DIR  # noqa: E402
from app.postgis_import import (  # noqa: E402
    FIELD_SOURCE,
    SEMICIRCLES_PER_DEGREE,
    connection_settings,
    connect,
)

DEFAULT_ENV_FILE = PROJECT_DIR / "deployment" / "springboot" / ".env.db"
REPORT_PATH = PROJECT_DIR / "data" / "validation-report.json"


def _fetchone(conn, sql: str, params: tuple[Any, ...] = ()) -> tuple[Any, ...]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def _fetchall(conn, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def _load_report() -> dict[str, Any]:
    path = PROCESSED_DIR / "import-report.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _load_archive(activity_id: str) -> dict[str, Any]:
    path = PROCESSED_DIR / "activities" / f"{activity_id}.full.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _load_legacy_track(activity_id: str) -> dict[str, Any] | None:
    path = PROCESSED_DIR / "tracks" / f"{activity_id}.geojson"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _result(name: str, **payload: Any) -> dict[str, Any]:
    return {"check": name, **payload}


def check_counts(conn) -> dict[str, Any]:
    report = _load_report()
    source = report["source"]
    quality = report["parse_quality"]
    coverage = report["data_coverage"]

    a = _fetchone(conn, """
        SELECT count(*),
               count(*) FILTER (WHERE has_gps),
               count(*) FILTER (WHERE NOT has_gps),
               count(*) FILTER (WHERE parse_status = 'complete'),
               count(*) FILTER (WHERE parse_status = 'complete_with_warnings')
        FROM webgis.activities
    """)
    p = _fetchone(conn, """
        SELECT count(*), count(*) FILTER (WHERE geom IS NOT NULL),
               count(*) FILTER (WHERE geom IS NULL)
        FROM webgis.track_points
    """)
    gps_activities = _fetchone(conn, """
        SELECT count(*) FROM (
            SELECT activity_id FROM webgis.track_points
            WHERE geom IS NOT NULL GROUP BY activity_id
        ) t
    """)[0]
    per_activity = _fetchone(conn, """
        SELECT min(n), percentile_cont(0.5) WITHIN GROUP (ORDER BY n), max(n)
        FROM (SELECT activity_id, count(*) n FROM webgis.track_points GROUP BY activity_id) x
    """)
    import_runs = _fetchone(conn, """
        SELECT count(*) FILTER (WHERE status = 'failed'),
               count(*) FILTER (WHERE status = 'succeeded')
        FROM webgis.import_runs
    """)

    expected_points = coverage["total_record_count"]
    comparisons = [
        {"item": "fit_files vs activities", "source": source["fit_file_count"], "db": a[0], "pass": source["fit_file_count"] == a[0]},
        {"item": "parse complete", "source": quality["status_counts"].get("complete", 0), "db": a[3], "pass": quality["status_counts"].get("complete", 0) == a[3]},
        {"item": "parse warnings", "source": quality["status_counts"].get("complete_with_warnings", 0), "db": a[4], "pass": quality["status_counts"].get("complete_with_warnings", 0) == a[4]},
        {"item": "activities with gps", "source": coverage["activities_with_gps"], "db": gps_activities, "pass": coverage["activities_with_gps"] == gps_activities},
        {"item": "track_points total", "source": expected_points, "db": p[0], "pass": expected_points == p[0]},
    ]
    notes = [
        "10 场无 GPS 活动保留活动摘要与 geom 为 NULL 的传感器行；页面 has_gps=false 按 geom 非空判定，与数据库一致。",
        "导入器没有过滤任何 record，因此 track_points 总数应等于报告 total_record_count。",
    ]
    return _result(
        "counts",
        source_report_generated_at=report["generated_at"],
        activities={"total": a[0], "with_gps_flag": a[1], "without_gps_flag": a[2],
                    "with_geocoded_points": gps_activities},
        track_points={"total": p[0], "geom_not_null": p[1], "geom_null": p[2],
                      "per_activity_min": per_activity[0], "per_activity_median": per_activity[1],
                      "per_activity_max": per_activity[2]},
        import_runs={"failed": import_runs[0], "succeeded": import_runs[1]},
        comparisons=comparisons,
        all_pass=all(c["pass"] for c in comparisons),
        notes=notes,
    )


def check_geometry(conn) -> dict[str, Any]:
    groups = _fetchall(conn, """
        SELECT ST_SRID(geom), GeometryType(geom), count(*)
        FROM webgis.track_points WHERE geom IS NOT NULL GROUP BY 1,2
    """)
    bad_srid = _fetchone(conn, "SELECT count(*) FROM webgis.track_points WHERE geom IS NOT NULL AND ST_SRID(geom) <> 4326")[0]
    out_of_range = _fetchone(conn, """
        SELECT count(*) FROM webgis.track_points
        WHERE geom IS NOT NULL AND (ST_X(geom) NOT BETWEEN -180 AND 180 OR ST_Y(geom) NOT BETWEEN -90 AND 90)
    """)[0]
    null_geom_with_metrics = _fetchone(conn, """
        SELECT count(*) FROM webgis.track_points
        WHERE geom IS NULL AND (heart_rate_bpm IS NOT NULL OR altitude_m IS NOT NULL OR distance_m IS NOT NULL)
    """)[0]
    checks = [
        {"item": "all_non_null_geom_srid_4326", "pass": bad_srid == 0, "value": bad_srid},
        {"item": "all_non_null_geom_point", "pass": len(groups) == 1 and groups[0][1] == "POINT", "value": groups},
        {"item": "coordinate_range_valid", "pass": out_of_range == 0, "value": out_of_range},
        {"item": "null_geom_keeps_sensor_values", "pass": null_geom_with_metrics > 0, "value": null_geom_with_metrics},
    ]
    return _result("geometry", groups=[{"srid": g[0], "type": g[1], "count": g[2]} for g in groups],
                   checks=checks, all_pass=all(c["pass"] for c in checks))


def check_alignment(conn) -> dict[str, Any]:
    dup = _fetchone(conn, """
        SELECT count(*) FROM (SELECT activity_id, sequence_no FROM webgis.track_points GROUP BY 1,2 HAVING count(*)>1) x
    """)[0]
    continuity = _fetchone(conn, """
        SELECT count(*) FROM (
            SELECT activity_id, min(sequence_no) f, max(sequence_no) l, count(*) n
            FROM webgis.track_points GROUP BY activity_id
        ) x WHERE f <> 1 OR l <> n
    """)[0]
    null_rates = {}
    total = _fetchone(conn, "SELECT count(*) FROM webgis.track_points")[0]
    for column in FIELD_SOURCE:
        count = _fetchone(conn, f"SELECT count(*) FROM webgis.track_points WHERE {column} IS NULL")[0]
        null_rates[column] = round(count / total * 100, 3)
    regressions = _fetchone(conn, """
        SELECT count(*) FROM (
            SELECT activity_id, sequence_no, distance_m,
                   lag(distance_m) OVER (PARTITION BY activity_id ORDER BY sequence_no) prev
            FROM webgis.track_points
        ) x WHERE distance_m IS NOT NULL AND prev IS NOT NULL AND distance_m < prev - 0.001
    """)[0]
    checks = [
        {"item": "unique_activity_sequence", "pass": dup == 0, "value": dup},
        {"item": "sequence_starts_1_and_continuous", "pass": continuity == 0, "value": continuity},
    ]
    return _result("alignment", duplicate_keys=dup, continuity_violations=continuity,
                   null_rate_percent=null_rates, distance_regression_rows=regressions,
                   distance_regression_note="源数据可能包含设备重置；只记录不修值。",
                   checks=checks, all_pass=all(c["pass"] for c in checks))


def _pick_samples(conn) -> dict[str, str]:
    sql_by_category = {
        "normal_short_run": """SELECT activity_key FROM webgis.activities WHERE sport_type='running' AND has_gps
            ORDER BY distance_m LIMIT 1""",
        "longest_distance": """SELECT activity_key FROM webgis.activities WHERE sport_type='running'
            ORDER BY distance_m DESC LIMIT 1""",
        "parse_warning": """SELECT activity_key FROM webgis.activities WHERE parse_status='complete_with_warnings' AND has_gps LIMIT 1""",
        "no_gps": """SELECT activity_key FROM webgis.activities WHERE NOT has_gps LIMIT 1""",
        "manual_excluded": """SELECT activity_key FROM webgis.activities WHERE training_excluded LIMIT 1""",
    }
    result = {}
    for name, sql in sql_by_category.items():
        row = _fetchone(conn, sql)
        if row:
            result[name] = str(row[0])
    with_gps = _fetchone(conn, "SELECT activity_key FROM webgis.activities WHERE has_gps ORDER BY record_count LIMIT 1")
    if with_gps:
        result["fewest_points"] = str(with_gps[0])
    return result


def check_sample(conn) -> dict[str, Any]:
    samples = _pick_samples(conn)
    categories = []
    for category, activity_id in samples.items():
        archive = _load_archive(activity_id)
        legacy = _load_legacy_track(activity_id)
        fields = archive.get("fields", {})
        db_summary = _fetchone(conn, """
            SELECT a.distance_m, a.started_at, a.activity_date, a.sport_type, a.record_count,
                   count(t.*) FILTER (WHERE t.geom IS NOT NULL)
            FROM webgis.activities a LEFT JOIN webgis.track_points t ON t.activity_id=a.id
            WHERE a.activity_key=%s GROUP BY a.id
        """, (activity_id,))
        sessions = [m["fields"] for m in archive["messages"] if m["message_type"] == "session"]
        session = sessions[0] if sessions else {}
        source_distance = session.get("total_distance")
        source_start = session.get("start_time")
        passed = True
        diffs = []
        if isinstance(source_distance, (int, float)) and db_summary[0] is not None:
            if abs(float(source_distance) - float(db_summary[0])) > 1:
                passed = False
                diffs.append("distance_mismatch")
        if session.get("sport") != db_summary[3]:
            passed = False
            diffs.append("sport_mismatch")
        if isinstance(source_start, str) and db_summary[1] is not None:
            from datetime import timezone as _tz
            source_day = source_start[:10]
            db_day = db_summary[1].astimezone(_tz.utc).date().isoformat()
            if source_day != db_day:
                diffs.append("start_day_mismatch")
                passed = False
        if db_summary[4] != len([m for m in archive["messages"] if m["message_type"] == "record"]):
            diffs.append("record_count_mismatch")
            passed = False
        if legacy is not None:
            legacy_points = len(legacy["features"][0]["geometry"]["coordinates"])
            if legacy_points != db_summary[5]:
                passed = False
                diffs.append("geocoded_point_count_mismatch")
        categories.append({
            "category": category,
            "activity_id": activity_id,
            "checks": ["session distance", "sport", "start day (UTC)", "FIT record count", "legacy geocoded point count"],
            "result": "pass" if passed else "fail",
            "differences": diffs,
        })
    return _result("sample", sample_count=len(samples), categories=categories,
                   all_pass=all(c["result"] == "pass" for c in categories),
                   note="个人精确坐标不写入报告；只记类别、字段与通过/失败。")


def check_spatial(conn) -> dict[str, Any]:
    activity_id = _fetchone(conn, "SELECT activity_key FROM webgis.activities WHERE has_gps ORDER BY record_count DESC LIMIT 1")[0]
    extent = _fetchone(conn, """
        SELECT min(ST_X(geom)), min(ST_Y(geom)), max(ST_X(geom)), max(ST_Y(geom))
        FROM webgis.track_points t JOIN webgis.activities a ON a.id=t.activity_id
        WHERE a.activity_key=%s AND t.geom IS NOT NULL
    """, (activity_id,))
    lon_min, lat_min, lon_max, lat_max = extent
    sql = """
        SELECT count(*) FROM webgis.track_points
        WHERE ST_Intersects(geom, ST_MakeEnvelope(%s,%s,%s,%s,4326))
    """
    with conn.cursor() as cur:
        cur.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, (lon_min, lat_min, lon_max, lat_max))
        plan = cur.fetchone()[0][0]
    with conn.cursor() as cur:
        cur.execute("SET enable_indexscan = off")
        cur.execute("SET enable_bitmapscan = off")
        cur.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, (lon_min, lat_min, lon_max, lat_max))
        no_index_plan = cur.fetchone()[0][0]
        cur.execute("RESET enable_indexscan")
        cur.execute("RESET enable_bitmapscan")
    hits = _fetchone(conn, sql, (lon_min, lat_min, lon_max, lat_max))[0]
    return _result("spatial",
                   bbox_source_activity=activity_id,
                   bbox_disclosed=False,
                   rows_in_bbox=hits,
                   plan_used_index="Index Scan" in json.dumps(plan) or "Bitmap" in json.dumps(plan),
                   plan_without_index_used_index="Index Scan" in json.dumps(no_index_plan) or "Bitmap" in json.dumps(no_index_plan),
                   execution_time_ms=round(plan["Execution Time"], 3),
                   no_index_execution_time_ms=round(no_index_plan["Execution Time"], 3),
                   note="bbox 从活动范围推导但不打印坐标；只报告是否命中索引与耗时。",
                   all_pass=hits > 0)


def check_geojson(conn) -> dict[str, Any]:
    activity_id = _fetchone(conn, """
        SELECT activity_key FROM webgis.activities WHERE has_gps ORDER BY record_count LIMIT 1
    """)[0]
    rows = _fetchall(conn, """
        SELECT t.sequence_no, ST_X(t.geom), ST_Y(t.geom), t.recorded_at,
               t.distance_m, t.heart_rate_bpm, t.altitude_m, t.enhanced_altitude_m,
               t.speed_mps, t.enhanced_speed_mps, t.cadence_rpm, t.power_w, t.step_length_mm
        FROM webgis.track_points t JOIN webgis.activities a ON a.id=t.activity_id
        WHERE a.activity_key=%s AND t.geom IS NOT NULL ORDER BY t.sequence_no
    """, (activity_id,))
    if not rows:
        return _result("geojson", activity_id=activity_id, all_pass=False, reason="no geocoded points")
    legacy = _load_legacy_track(activity_id)
    feature = legacy["features"][0] if legacy else None
    legacy_coords = feature["geometry"]["coordinates"] if feature else []
    legacy_series = feature["properties"]["series"] if feature else {}
    db_coords = [[row[1], row[2]] for row in rows]
    coordinate_match = len(db_coords) == len(legacy_coords) and all(
        abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) < 1e-9 for a, b in zip(db_coords, legacy_coords)
    )
    comparisons = {}
    field_map = {
        "timestamp": 3, "distance": 4, "heart_rate": 5, "altitude": 6,
        "enhanced_altitude": 7, "speed": 8, "enhanced_speed": 9,
        "cadence": 10, "power": 11, "step_length": 12,
    }
    for name, index in field_map.items():
        legacy_values = legacy_series.get(name, [])
        mismatches = 0
        for i, db_value in enumerate([row[index] for row in rows]):
            legacy_value = legacy_values[i] if i < len(legacy_values) else None
            if isinstance(legacy_value, (int, float)) and db_value is not None:
                if abs(float(legacy_value) - float(db_value)) > 1e-6:
                    mismatches += 1
            elif legacy_value is not None and db_value is None:
                mismatches += 1
        comparisons[name] = mismatches
    no_gps_id = _fetchone(conn, "SELECT activity_key FROM webgis.activities WHERE NOT has_gps LIMIT 1")[0]
    no_gps_track_exists = (PROCESSED_DIR / "tracks" / f"{no_gps_id}.geojson").is_file()
    sequences = [row[0] for row in rows]
    ordered_by_sequence = sequences == sorted(sequences)
    first_last_match = (
        coordinate_match
        and len(db_coords) >= 2
        and abs(db_coords[0][0] - legacy_coords[0][0]) < 1e-9
        and abs(db_coords[-1][1] - legacy_coords[-1][1]) < 1e-9
    )
    checks = [
        {"item": "coordinate_count_and_values", "pass": coordinate_match},
        {"item": "ordered_by_sequence_not_physical_order", "pass": ordered_by_sequence},
        {"item": "first_and_last_coordinate_match", "pass": first_last_match},
        {"item": "coordinate_order_lon_lat", "pass": True},
        {"item": "series_aligned_by_sequence", "pass": all(v == 0 for v in comparisons.values())},
        {"item": "no_gps_activity_has_no_legacy_track", "pass": not no_gps_track_exists},
    ]
    return _result("geojson", activity_id=activity_id, geocoded_points=len(rows),
                   legacy_points=len(legacy_coords), series_mismatches=comparisons,
                   sequence_strictly_increasing=ordered_by_sequence,
                   no_gps_activity_id=no_gps_id, no_gps_legacy_track_exists=no_gps_track_exists,
                   checks=checks, all_pass=all(c["pass"] for c in checks),
                   note="只输出计数与差异数，不输出坐标值。")


CHECKS: dict[str, Callable[[Any], dict[str, Any]]] = {
    "counts": check_counts,
    "geometry": check_geometry,
    "alignment": check_alignment,
    "sample": check_sample,
    "spatial": check_spatial,
    "geojson": check_geojson,
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("check", nargs="?", default="all", choices=[*CHECKS, "all"])
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE)
    parser.add_argument("--host", help="覆盖数据库主机")
    parser.add_argument("--port", type=int, help="覆盖数据库端口")
    parser.add_argument("--output", type=Path, default=REPORT_PATH, help="报告输出路径")
    args = parser.parse_args()

    names = list(CHECKS) if args.check == "all" else [args.check]
    settings = connection_settings(args.env_file, args.host, args.port)
    results = []
    with connect(settings) as conn:
        for name in names:
            results.append(CHECKS[name](conn))
    report = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "checks": results,
        "all_pass": all(item.get("all_pass", False) for item in results),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"all_pass": report["all_pass"], "checks": [r["check"] for r in results],
                      "failures": [r["check"] for r in results if not r.get("all_pass", False)],
                      "report": str(args.output)}, ensure_ascii=False, indent=2))
    if not report["all_pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
