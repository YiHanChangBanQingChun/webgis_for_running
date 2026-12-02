package dev.runningatlas.api.config;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

/**
 * 阶段 07：database 模式启动时校验 JDBC 凭据是否齐全。
 *
 * <p>避免环境变量未生效时静默用空密码连库，产生难懂的 SCRAM 认证错误；
 * 这里在启动阶段就给出明确提示，并阻止应用以错误配置启动。
 */
@Component
@ConditionalOnProperty(name = "running-webgis.data-source", havingValue = "database")
public class DatabaseStartupValidator implements ApplicationRunner {
    private final String username;
    private final String password;

    public DatabaseStartupValidator(
            @Value("${spring.datasource.username:}") String username,
            @Value("${spring.datasource.password:}") String password) {
        this.username = username;
        this.password = password;
    }

    @Override
    public void run(ApplicationArguments args) {
        if (username == null || username.isBlank()) {
            throw new IllegalStateException(
                    "database 模式缺少 SPRING_DATASOURCE_USERNAME；请按阶段 07 README 设置环境变量。");
        }
        if (password == null || password.isBlank()) {
            throw new IllegalStateException(
                    "database 模式缺少 SPRING_DATASOURCE_PASSWORD；请直接运行 ./run_database_mode.sh，不要手工拼命令或依赖 shell 变量。");
        }
    }
}
