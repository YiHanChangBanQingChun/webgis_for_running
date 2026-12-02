"""FIT 归档 → PostGIS 导入命令行入口。

示例：
    .venv/bin/python backend/scripts/import_postgis.py --source data/newdata.../export... --dry-run
    .venv/bin/python backend/scripts/import_postgis.py --source ... --limit 1
    .venv/bin/python backend/scripts/import_postgis.py --source ... --stage-only
    .venv/bin/python backend/scripts/import_postgis.py --commit-run 1
    .venv/bin/python backend/scripts/import_postgis.py --rollback-run 1

密码从 --env-file（默认 deployment/springboot/.env.db）或 PGPASSWORD 读取，绝不当命令行参数。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_DIR = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.paths import DEFAULT_FIT_SOURCE, PROCESSED_DIR  # noqa: E402
from app.postgis_import import (  # noqa: E402
    SOURCE_NAME,
    Counters,
    activity_summary_from_archive,
    build_point_rows,
    candidate_activities,
    connect,
    connection_settings,
    existing_source,
    finish_run,
    load_archive,
    load_overrides,
    manifest_hash,
    print_summary,
    promote_activity,
    register_run,
    stage_points,
    staging_stats,
)

# PROJECT_DIR 是仓库根；凭据在本机未跟踪的 deployment/springboot/.env.db。
DEFAULT_ENV_FILE = PROJECT_DIR / "deployment" / "springboot" / ".env.db"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", type=Path, default=DEFAULT_FIT_SOURCE, help="本次 FIT 导出目录（含 .fit 文件）")
    parser.add_argument("--processed-dir", type=Path, default=PROCESSED_DIR, help="派生归档目录（含 activities/*.full.json）")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV_FILE, help="数据库凭据文件，默认 deployment/springboot/.env.db")
    parser.add_argument("--host", help="覆盖数据库主机，默认取 PGHOST 或 127.0.0.1")
    parser.add_argument("--port", type=int, help="覆盖数据库端口，默认取 PGPORT 或 15432")
    parser.add_argument("--dry-run", action="store_true", help="只读取、统计和验证，不连接数据库、不写入")
    parser.add_argument("--limit", type=int, help="只处理前 N 个活动，供单场试导入")
    parser.add_argument("--stage-only", action="store_true", help="只写 staging 和 import_runs，不 promote 到正式表")
    parser.add_argument("--commit-run", type=int, help="把指定 run 已暂存的批次校验后写入正式表")
    parser.add_argument("--rollback-run", type=int, help="清理指定 run 的 staging 并把批次标记为 failed")
    parser.add_argument("--keep-staging", action="store_true", help="调试时保留 staging 行，默认在 promote 后清理")
    return parser


def _run_import(args: argparse.Namespace) -> int:
    source = args.source.expanduser().resolve()
    processed = args.processed_dir.expanduser().resolve()
    if not source.is_dir():
        raise SystemExit(f"FIT 源目录不存在：{source}")
    fit_files = sorted(source.glob("*.fit"))
    all_pairs = candidate_activities(source, processed, None)
    pairs = all_pairs[: args.limit] if args.limit is not None else all_pairs
    missing = len(fit_files) - len(all_pairs)
    counters = Counters(source_files=len(fit_files))
    overrides = load_overrides(processed.parent)
    manifest = manifest_hash(fit_files)

    if args.dry_run:
        for activity_id, archive_path in pairs:
            counters.activities_seen += 1
            rows = build_point_rows(load_archive(archive_path)["messages"], counters)
            for _ in rows:  # dry-run 只统计，不累积逐点数据
                pass
        if missing and args.limit is None:
            counters.rejected["missing_archive"] = missing
        print_summary("dry-run", counters, "dry-run", source, True)
        return 0

    settings = connection_settings(args.env_file, args.host, args.port)
    with connect(settings) as conn:
        run_id = register_run(conn, settings, source, args.stage_only, manifest)
        for activity_id, archive_path in pairs:
            try:
                counters.activities_seen += 1
                archive = load_archive(archive_path)
                summary = activity_summary_from_archive(archive, overrides)
                sha = archive["source"]["sha256"]
                old_pk, old_sha, _ = existing_source(conn, activity_id)
                if old_sha == sha and old_pk is not None:
                    counters.activities_unchanged += 1
                    continue

                staged = stage_points(
                    conn, run_id, activity_id,
                    build_point_rows(archive["messages"], counters), counters,
                )
                stats = staging_stats(conn, run_id, activity_id)
                if staged == 0 or stats["total"] != staged or stats["first"] != 1 or stats["last"] != staged:
                    counters.rejected["staging_validation_failed"] += 1
                    continue
                if not args.stage_only:
                    replaced, inserted = promote_activity(
                        conn, run_id, activity_id, summary, archive,
                        replace_points=True, keep_staging=args.keep_staging,
                    )
                    if replaced:
                        if old_pk is None:
                            counters.activities_inserted += 1
                        else:
                            counters.activities_updated += 1
                        counters.points_inserted += inserted
            except Exception as error:  # 单个活动失败不影响整批其余活动
                counters.rejected["activity_failed"] += 1
                print(f"activity {activity_id} failed: {type(error).__name__}: {error}", file=sys.stderr)
        if missing and args.limit is None:
            counters.rejected["missing_archive"] += missing
        status = "succeeded" if counters.rejected["activity_failed"] == 0 else "failed"
        finish_run(conn, run_id, counters, status, False)
        print_summary(run_id, counters, status, source, False)
        return 0 if status == "succeeded" else 1


def _commit_run(args: argparse.Namespace) -> int:
    settings = connection_settings(args.env_file, args.host, args.port)
    counters = Counters()
    with connect(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT DISTINCT s.activity_key, s.activity_id
                   FROM webgis.import_staging_points s
                   JOIN webgis.import_runs r ON r.id = s.run_id
                   WHERE s.run_id = %s ORDER BY s.activity_key""",
                (args.commit_run,),
            )
            pending = cur.fetchall()
        for activity_key, activity_pk in pending:
            archive_path = args.processed_dir / "activities" / f"{activity_key}.full.json"
            if not archive_path.is_file():
                counters.rejected["missing_archive"] += 1
                continue
            archive = load_archive(archive_path)
            overrides = load_overrides(args.processed_dir.parent)
            summary = activity_summary_from_archive(archive, overrides)
            stats = staging_stats(conn, args.commit_run, activity_key)
            if stats["first"] != 1 or stats["last"] != stats["total"]:
                counters.rejected["staging_validation_failed"] += 1
                continue
            _, inserted = promote_activity(
                conn, args.commit_run, activity_key, summary, archive,
                replace_points=True, keep_staging=args.keep_staging,
            )
            counters.activities_updated += 1
            counters.points_inserted += inserted
        status = "succeeded" if counters.rejected["activity_failed"] == 0 else "failed"
        finish_run(conn, args.commit_run, counters, status, False)
        print_summary(args.commit_run, counters, status, args.source, False)
        return 0


def _rollback_run(args: argparse.Namespace) -> int:
    settings = connection_settings(args.env_file, args.host, args.port)
    counters = Counters()
    with connect(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM webgis.import_staging_points WHERE run_id = %s", (args.rollback_run,))
        finish_run(conn, args.rollback_run, counters, "failed", False)
        print_summary(args.rollback_run, counters, "failed", args.source, False)
    return 0


def main() -> None:
    args = _parser().parse_args()
    if args.commit_run is not None and args.rollback_run is not None:
        raise SystemExit("--commit-run 与 --rollback-run 不能同时使用。")
    if args.rollback_run is not None:
        raise SystemExit(_rollback_run(args))
    if args.commit_run is not None:
        raise SystemExit(_commit_run(args))
    raise SystemExit(_run_import(args))


if __name__ == "__main__":
    main()
