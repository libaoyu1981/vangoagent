package cn.iocoder.yudao.module.system.controller.admin.auth.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.util.Map;
import java.util.Set;

@Schema(description = "管理后台 - Agent 平台权限快照 Response VO")
@Data
@NoArgsConstructor
@AllArgsConstructor
@Builder
public class AgentPermissionRespVO {

    @Schema(description = "用户编号", requiredMode = Schema.RequiredMode.REQUIRED, example = "1024")
    private Long userId;

    @Schema(description = "角色标识数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private Set<String> roles;

    @Schema(description = "Agent 业务能力权限数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private Set<String> permissions;

    @Schema(description = "部门编号", example = "2048")
    private Long deptId;

    @Schema(description = "数据范围：ALL/ORG/NONE", example = "ORG")
    private String dataScope;

    @Schema(description = "项目可扩展数据范围")
    private Map<String, Object> scopes;

    @Schema(description = "兼容旧版 biao 地区范围；新项目优先使用 scopes")
    private String regionScope;
}
