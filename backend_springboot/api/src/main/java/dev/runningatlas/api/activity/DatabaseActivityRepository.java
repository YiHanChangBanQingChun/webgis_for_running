package dev.runningatlas.api.activity;

import dev.runningatlas.api.common.ApiException;
import dev.runningatlas.api.config.DatabaseProperties;
import dev.runningatlas.api.config.RunningWebgisProperties;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.node.ArrayNode;
import tools.jackson.databind.node.JsonNodeFactory;
import tools.jackson.databind.node.ObjectNode;

import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * 阶段 07：PostgreSQL/PostGIS 数据访问实现。
 *
 * <p>只返回与 JSON 版同形的 JsonNode，Service 层无需改动。所有 SQL 使用 JdbcTemplate 参数化占位符，
 * 不做字符串拼接。单次只加载一个活动的逐点数据，不会把全部 track_points 读入内存。
 *
 * <p>athlete-profile 与 spatial-grid 不来自 FIT：前者是手工同步的配置，后者是 Python 预计算的
 * 250 米 Web Mercator 网格；数据库没有对应表，因此仍从派生文件读取，保持与 JSON 版一致。
 */
@Repository
@ConditionalOnProperty(name = "running-webgis.data-source", havingValue = "database")
public class DatabaseActivityRepository implements ActivityDataRepository {
    private static final Pattern SAFE_ID = Pattern.compile("^[A-Za-z0-9_-]+$");
    private static final DateTimeFormatter UTC = DateTimeFormatter.ISO_OFFSET_DATE_TIME;

    /** JSON 版派生数据用 +00:00 表示 UTC；DateTimeFormatter 默认输出 Z，统一为同一文本。 */
    private static String jsonUtc(OffsetDateTime value) {
        return UTC.format(value).replace("Z", "+00:00");
    }

    private final JdbcTemplate jdbc;
    private final ObjectMapper objectMapper;
    private final DatabaseProperties databaseProperties;
    private final Path dataDirectory;

    public DatabaseActivityRepository(JdbcTemplate jdbc, ObjectMapper objectMapper,
                                      DatabaseProperties databaseProperties,
                                      RunningWebgisProperties runningProperties) {
        this.jdbc = jdbc;
        this.objectMapper = objectMapper;
        this.databaseProperties = databaseProperties;
        this.dataDirectory = runningProperties.resolvedDataDirectory();
    }

    /** 启动与每次请求前探测数据库；不可用时抛出 503，避免误报 api_ready。 */
    private void requireDatabase() {
        try {
            jdbc.queryForObject("SELECT 1", Integer.class);
        } catch (DataAccessException exception) {
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "数据库不可用，数据未就绪。");
        }
    }

    private static Double nullableDouble(ResultSet rs, String column) throws SQLException {
        double value = rs.getDouble(column);
        return rs.wasNull() ? null : value;
    }

    private static String utcText(ResultSet rs, String column) throws SQLException {
        Timestamp value = rs.getTimestamp(column);
        if (value == null) {
            return null;
        }
        OffsetDateTime utc = value.toInstant().atOffset(ZoneOffset.UTC);
        return jsonUtc(utc);
    }

    private static void putNullable(ObjectNode node, String field, Double value) {
        if (value == null) {
            node.putNull(field);
        } else {
            node.put(field, value);
        }
    }

    private static void putText(ObjectNode node, String field, String value) {
        if (value == null) {
            node.putNull(field);
        } else {
            node.put(field, value);
        }
    }

    /** FIT 未知运动类型以数字代码保存；JSON 版是数字，数据库列是 TEXT，这里按原类型还原。 */
    private static void putSport(ObjectNode node, String field, String value) {
        if (value == null) {
            node.putNull(field);
        } else if (value.matches("-?\\d+")) {
            node.put(field, Long.parseLong(value));
        } else {
            node.put(field, value);
        }
    }

    private static ObjectNode activityNode(ResultSet rs) throws SQLException {
        ObjectNode node = JsonNodeFactory.instance.objectNode();
        node.put("id", rs.getString("activity_key"));
        putText(node, "source_file", rs.getString("source_path_label"));
        putText(node, "parse_status", rs.getString("parse_status"));
        putText(node, "parse_error", rs.getString("parse_error"));
        putText(node, "date", rs.getDate("activity_date") == null ? null : rs.getDate("activity_date").toLocalDate().toString());
        String startedAt = utcText(rs, "started_at");
        putText(node, "start_time", startedAt);
        putText(node, "timezone_evidence", rs.getString("timezone_evidence"));
        // JSON 版保留 FIT session.start_time 原始文本；数据库只存规范化 UTC 时间。
        // 用 UTC 本地时间部分还原，保持与常见 FIT date_time 的页面显示一致。
        putText(node, "original_start_time",
                startedAt == null ? null : startedAt.replace("+00:00", ""));
        putSport(node, "sport", rs.getString("sport_type"));
        putSport(node, "sub_sport", rs.getString("sub_sport"));
        putNullable(node, "distance_m", nullableDouble(rs, "distance_m"));
        putNullable(node, "elapsed_s", nullableDouble(rs, "elapsed_seconds"));
        putNullable(node, "timer_s", nullableDouble(rs, "timer_seconds"));
        putNullable(node, "calories", nullableDouble(rs, "calories"));
        putNullable(node, "average_heart_rate", nullableDouble(rs, "average_heart_rate_bpm"));
        putNullable(node, "max_heart_rate", nullableDouble(rs, "max_heart_rate_bpm"));
        putNullable(node, "average_speed_mps", nullableDouble(rs, "average_speed_mps"));
        Double averageSpeed = nullableDouble(rs, "average_speed_mps");
        putNullable(node, "average_pace_s_per_km",
                averageSpeed == null || averageSpeed == 0 ? null : 1000.0 / averageSpeed);
        putNullable(node, "total_ascent_m", nullableDouble(rs, "total_ascent_m"));
        putNullable(node, "total_descent_m", nullableDouble(rs, "total_descent_m"));
        node.put("record_count", rs.getInt("record_count"));
        node.put("has_gps", rs.getBoolean("has_gps"));
        node.put("metrics_derived_from_records", false);
        putText(node, "full_data_path", rs.getString("full_data_path"));
        putText(node, "track_path", rs.getString("track_path"));
        node.put("include_in_running_stats", rs.getBoolean("training_included"));
        // JSON 版只有被人工标注的活动才有 training_excluded / user_note 字段。
        boolean excluded = rs.getBoolean("training_excluded");
        String note = rs.getString("user_note");
        if (excluded || note != null) {
            node.put("training_excluded", excluded);
        }
        if (note != null) {
            putText(node, "user_note", note);
        }
        return node;
    }

    private static final String ACTIVITY_SELECT = """
            SELECT a.activity_key, a.sport_type, a.sub_sport, a.started_at, a.activity_date,
                   a.timezone_evidence, a.elapsed_seconds, a.timer_seconds, a.distance_m,
                   a.has_gps, a.training_included, a.training_excluded, a.user_note,
                   a.average_heart_rate_bpm, a.max_heart_rate_bpm, a.average_speed_mps,
                   a.total_ascent_m, a.total_descent_m, a.calories, a.record_count,
                   a.parse_status, a.parse_error, a.full_data_path, a.track_path,
                   s.source_path_label
            FROM webgis.activities a
            LEFT JOIN webgis.activity_sources s ON s.activity_id = a.id AND s.source = 'fit'
            """;

    @Override
    public ArrayNode activities() {
        requireDatabase();
        ArrayNode items = JsonNodeFactory.instance.arrayNode();
        jdbc.query(ACTIVITY_SELECT + " ORDER BY a.activity_key",
                (org.springframework.jdbc.core.RowCallbackHandler) rs -> items.add(activityNode(rs)));
        return items;
    }

    @Override
    public ArrayNode calendar() {
        requireDatabase();
        Map<String, ObjectNode> grouped = new LinkedHashMap<>();
        jdbc.query(ACTIVITY_SELECT + " ORDER BY a.activity_date, a.activity_key",
                (org.springframework.jdbc.core.RowCallbackHandler) rs -> {
            ObjectNode activity = activityNode(rs);
            String day = activity.path("date").asText("");
            if (day.isEmpty()) {
                return;
            }
            ObjectNode row = grouped.computeIfAbsent(day, key -> {
                ObjectNode created = JsonNodeFactory.instance.objectNode();
                created.put("date", key);
                created.put("activity_count", 0);
                created.put("distance_m", 0.0);
                created.put("elapsed_s", 0.0);
                created.put("calories", 0.0);
                created.set("activity_ids", JsonNodeFactory.instance.arrayNode());
                return created;
            });
            row.put("activity_count", row.path("activity_count").asInt() + 1);
            if (!activity.path("training_excluded").asBoolean(false)) {
                row.put("distance_m", row.path("distance_m").asDouble() + activity.path("distance_m").asDouble());
            }
            row.put("elapsed_s", row.path("elapsed_s").asDouble() + activity.path("elapsed_s").asDouble());
            row.put("calories", row.path("calories").asDouble() + activity.path("calories").asDouble());
            ((ArrayNode) row.path("activity_ids")).add(activity.path("id").asText());
        });
        ArrayNode result = JsonNodeFactory.instance.arrayNode();
        grouped.values().forEach(result::add);
        return result;
    }

    @Override
    public ObjectNode qualityReport() {
        requireDatabase();
        Map<String, Object> summary;
        try {
            summary = jdbc.queryForMap("""
                    SELECT count(*) AS activity_count,
                           count(*) FILTER (WHERE has_gps) AS activities_with_gps,
                           count(*) FILTER (WHERE parse_status IN ('complete','complete_with_warnings')) AS successful,
                           coalesce(sum(record_count), 0)::bigint AS total_record_count,
                           min(activity_date) AS first_date, max(activity_date) AS last_date
                    FROM webgis.activities
                    """);
        } catch (DataAccessException exception) {
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "读取数据库质量信息失败。");
        }
        Map<String, Object> migration;
        try {
            migration = jdbc.queryForMap(
                    "SELECT count(*) AS applied FROM public.schema_migrations WHERE version = ?",
                    databaseProperties.schemaVersion());
        } catch (DataAccessException exception) {
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "读取 schema 版本失败。");
        }
        Map<String, Object> run;
        try {
            run = jdbc.queryForMap("""
                    SELECT count(*) AS succeeded FROM webgis.import_runs
                    WHERE status = 'succeeded' AND dry_run = false
                    """);
        } catch (DataAccessException exception) {
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "读取导入批次失败。");
        }

        long activities = ((Number) summary.get("activity_count")).longValue();
        boolean schemaReady = ((Number) migration.get("applied")).longValue() > 0;
        boolean importReady = ((Number) run.get("succeeded")).longValue() > 0 && activities > 0;
        boolean ready = schemaReady && importReady;

        ObjectNode report = JsonNodeFactory.instance.objectNode();
        report.put("schema_version", 1);
        report.put("data_source", "database");
        ObjectNode source = report.putObject("source");
        source.put("activity_count", activities);
        ObjectNode coverage = report.putObject("data_coverage");
        coverage.put("activities_with_gps", ((Number) summary.get("activities_with_gps")).longValue());
        coverage.put("total_record_count", ((Number) summary.get("total_record_count")).longValue());
        ObjectNode range = coverage.putObject("date_range");
        range.put("start", summary.get("first_date") == null ? null : summary.get("first_date").toString());
        range.put("end", summary.get("last_date") == null ? null : summary.get("last_date").toString());
        ObjectNode readiness = report.putObject("readiness");
        ObjectNode rules = readiness.putObject("rules");
        rules.put("schema_migration_applied", schemaReady);
        rules.put("import_batch_succeeded", importReady);
        rules.put("has_at_least_one_activity", activities > 0);
        readiness.put("api_ready", ready);
        readiness.put("message", ready
                ? "数据库 schema 与导入批次满足只读 API 条件。"
                : "数据库 schema 或导入批次未就绪。");
        return report;
    }

    @Override
    public ObjectNode spatialGrid() {
        return requireFile("spatial-grid.json", "空间网格不存在；请先运行 build_spatial_grid.py。", HttpStatus.SERVICE_UNAVAILABLE);
    }

    @Override
    public ObjectNode athleteProfile() {
        return requireFile("athlete-profile.json", "运动员配置尚未同步。", HttpStatus.NOT_FOUND);
    }

    private ObjectNode requireFile(String filename, String message, HttpStatus status) {
        Path path = dataDirectory.resolve(filename).toAbsolutePath().normalize();
        if (!path.startsWith(dataDirectory) || !Files.isRegularFile(path)) {
            throw new ApiException(status, message);
        }
        try {
            JsonNode node = objectMapper.readTree(Files.readAllBytes(path));
            if (node instanceof ObjectNode object) {
                return object;
            }
        } catch (Exception exception) {
            throw new ApiException(HttpStatus.INTERNAL_SERVER_ERROR, "读取 " + filename + " 失败。");
        }
        throw new ApiException(HttpStatus.INTERNAL_SERVER_ERROR, filename + " 的顶层结构应为 JSON 对象。");
    }

    @Override
    public ObjectNode track(String activityId) {
        if (activityId == null || !SAFE_ID.matcher(activityId).matches()) {
            throw new ApiException(HttpStatus.BAD_REQUEST, "活动 ID 格式不合法。");
        }
        requireDatabase();
        Integer exists = jdbc.queryForObject(
                "SELECT count(*) FROM webgis.activities WHERE activity_key = ?", Integer.class, activityId);
        if (exists == null || exists == 0) {
            throw new ApiException(HttpStatus.NOT_FOUND, "未找到该活动。");
        }
        ArrayNode coordinates = JsonNodeFactory.instance.arrayNode();
        ObjectNode series = JsonNodeFactory.instance.objectNode();
        String[] fields = {"timestamp", "distance", "heart_rate", "enhanced_speed", "speed",
                "altitude", "enhanced_altitude", "cadence", "power", "step_length",
                "stance_time", "vertical_oscillation", "vertical_ratio"};
        String[] columns = {"recorded_at", "distance_m", "heart_rate_bpm", "enhanced_speed_mps",
                "speed_mps", "altitude_m", "enhanced_altitude_m", "cadence_rpm", "power_w", "step_length_mm"};
        ArrayNode[] arrays = new ArrayNode[fields.length];
        for (int i = 0; i < fields.length; i++) {
            arrays[i] = series.putArray(fields[i]);
        }
        jdbc.query("""
                SELECT ST_X(t.geom) AS lon, ST_Y(t.geom) AS lat, t.recorded_at,
                       t.distance_m, t.heart_rate_bpm, t.enhanced_speed_mps, t.speed_mps,
                       t.altitude_m, t.enhanced_altitude_m, t.cadence_rpm, t.power_w, t.step_length_mm
                FROM webgis.track_points t
                JOIN webgis.activities a ON a.id = t.activity_id
                WHERE a.activity_key = ? AND t.geom IS NOT NULL
                ORDER BY t.sequence_no
                """, rs -> {
            ArrayNode coordinate = coordinates.addArray();
            coordinate.add(rs.getDouble("lon"));
            coordinate.add(rs.getDouble("lat"));
            for (int i = 0; i < columns.length; i++) {
                if ("recorded_at".equals(columns[i])) {
                    String text = utcText(rs, columns[i]);
                    // 页面 series.timestamp 是 FIT 原始 naive 文本，不带 offset。
                    arrays[i].add(text == null ? null : text.replace("+00:00", ""));
                    continue;
                }
                Double value = nullableDouble(rs, columns[i]);
                if (value == null) {
                    arrays[i].addNull();
                } else {
                    arrays[i].add(value);
                }
            }
            // 归档中三列一直是全 NULL；页面 series 仍需要同长度数组保持对齐。
            arrays[10].addNull();
            arrays[11].addNull();
            arrays[12].addNull();
        }, activityId);
        if (coordinates.isEmpty()) {
            throw new ApiException(HttpStatus.NOT_FOUND, "该活动没有可用 GPS 轨迹。");
        }
        Map<String, Object> meta = jdbc.queryForMap(
                "SELECT activity_date, sport_type FROM webgis.activities WHERE activity_key = ?", activityId);
        ObjectNode feature = JsonNodeFactory.instance.objectNode();
        feature.put("type", "Feature");
        ObjectNode properties = feature.putObject("properties");
        properties.put("activity_id", activityId);
        java.sql.Date activityDate = (java.sql.Date) meta.get("activity_date");
        putText(properties, "date", activityDate == null ? null : activityDate.toLocalDate().toString());
        putSport(properties, "sport", (String) meta.get("sport_type"));
        properties.put("coordinate_series_schema", "Each array value aligns by index with geometry.coordinates.");
        properties.set("series", series);
        ObjectNode geometry = feature.putObject("geometry");
        geometry.put("type", "LineString");
        geometry.set("coordinates", coordinates);
        ObjectNode collection = JsonNodeFactory.instance.objectNode();
        collection.put("type", "FeatureCollection");
        ArrayNode features = collection.putArray("features");
        features.add(feature);
        return collection;
    }
}
