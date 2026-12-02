package dev.runningatlas.api.activity;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.ArrayNode;
import tools.jackson.databind.node.ObjectNode;

/**
 * 阶段 07 的数据访问契约。
 *
 * <p>Service 与 Controller 只依赖本接口；JSON 派生文件版和 PostgreSQL/PostGIS 版分别实现。
 * 方法返回仍为 JsonNode，确保现有 API 契约和 Service 层计算口径不变。
 */
public interface ActivityDataRepository {
    /** @return 活动摘要数组，供上层筛选、排序与分页 */
    ArrayNode activities();

    /** @return 预计算运动日历数组 */
    ArrayNode calendar();

    /** @return 导入质量报告对象，含 readiness */
    ObjectNode qualityReport();

    /** @return 预计算空间网格对象 */
    ObjectNode spatialGrid();

    /** @return 运动员配置对象；尚未同步时由实现抛 404 */
    ObjectNode athleteProfile();

    /** @param activityId 活动 ID（字符串，仅允许安全字符） @return 指定活动的 GeoJSON 轨迹 */
    ObjectNode track(String activityId);
}
