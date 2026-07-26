package cn.iocoder.yudao.module.mdm.controller.admin.org.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(description = "管理后台 - 组织机构精简 Response VO")
@Data
public class OrganizationSimpleRespVO {

    @Schema(description = "编号", example = "1")
    private Long id;

    @Schema(description = "组织编码", example = "JT34010000")
    private String code;

    @Schema(description = "组织名称", example = "浙江交投")
    private String name;

    @Schema(description = "上级ID", example = "0")
    private Long parentId;

}
