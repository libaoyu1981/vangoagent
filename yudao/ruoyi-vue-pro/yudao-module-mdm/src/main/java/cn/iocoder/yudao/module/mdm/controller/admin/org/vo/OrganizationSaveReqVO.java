package cn.iocoder.yudao.module.mdm.controller.admin.org.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.Data;

@Schema(description = "管理后台 - 组织机构创建/修改 Request VO")
@Data
public class OrganizationSaveReqVO {

    @Schema(description = "编号", example = "1")
    private Long id;

    @Schema(description = "组织编码", requiredMode = Schema.RequiredMode.REQUIRED, example = "JT34010000")
    @NotBlank(message = "组织编码不能为空")
    @Size(max = 20, message = "组织编码长度不能超过 20 个字符")
    private String code;

    @Schema(description = "组织名称", requiredMode = Schema.RequiredMode.REQUIRED, example = "浙江交投高速公路油品销售有限公司")
    @NotBlank(message = "组织名称不能为空")
    @Size(max = 100, message = "组织名称长度不能超过 100 个字符")
    private String name;

    @Schema(description = "层级: 1=总部 2=公司 3=片区", requiredMode = Schema.RequiredMode.REQUIRED, example = "1")
    @NotNull(message = "层级不能为空")
    private Integer level;

    @Schema(description = "上级ID", example = "0")
    private Long parentId;

    @Schema(description = "上级编码", example = "JT00000000")
    @Size(max = 20, message = "上级编码长度不能超过 20 个字符")
    private String parentCode;

    @Schema(description = "SAP编码", example = "SAP001")
    @Size(max = 20, message = "SAP编码长度不能超过 20 个字符")
    private String sapCode;

    @Schema(description = "石化报表名称", example = "浙江交投")
    @Size(max = 100, message = "石化报表名称长度不能超过 100 个字符")
    private String sinopecName;

    @Schema(description = "状态: 0=停用 1=启用", example = "1")
    private Integer status;

    @Schema(description = "排序号", example = "0")
    private Integer sort;

}
