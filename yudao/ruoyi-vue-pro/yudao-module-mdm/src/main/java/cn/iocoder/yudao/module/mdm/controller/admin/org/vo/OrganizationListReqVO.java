package cn.iocoder.yudao.module.mdm.controller.admin.org.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(description = "管理后台 - 组织机构列表查询 Request VO")
@Data
public class OrganizationListReqVO {

    @Schema(description = "组织名称（模糊搜索）", example = "交投")
    private String name;

    @Schema(description = "组织编码", example = "JT")
    private String code;

    @Schema(description = "状态", example = "1")
    private Integer status;

}
