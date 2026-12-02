package dev.runningatlas.api.config;

import org.springframework.boot.context.properties.ConfigurationProperties;

/**
 * 阶段 07 数据源配置。
 *
 * <p>{@code data-source} 决定使用 JSON 派生文件还是 PostgreSQL/PostGIS；
 * schema 版本由阶段 04/05 的版本化 SQL 迁移管理，不在本应用重复引入迁移工具。
 *
 * @param dataSource 数据源类型：json 或 database
 * @param schemaVersion 当前应用期望的 schema 版本，用于 readiness 判断
 */
@ConfigurationProperties(prefix = "running-webgis")
public record DatabaseProperties(String dataSource, String schemaVersion) {
    /** 为未配置的属性提供默认回退，保证旧配置仍以 JSON 数据源启动。 */
    public DatabaseProperties {
        if (dataSource == null || dataSource.isBlank()) {
            dataSource = "json";
        }
        if (schemaVersion == null || schemaVersion.isBlank()) {
            schemaVersion = "V2__activity_model";
        }
    }

    /** 是否使用数据库作为数据源。 */
    public boolean isDatabase() {
        return "database".equalsIgnoreCase(dataSource);
    }
}
