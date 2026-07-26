package cn.iocoder.yudao.module.mdm.controller.admin.stationtagcategory.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

@Schema(description = "管理后台 - 标签分类创建/修改 Request VO")
@Data
public class StationTagCategorySaveReqVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "分类名称", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotBlank(message = "分类名称不能为空")
    @Size(max = 50, message = "分类名称长度不能超过 50 个字符")
    private String name;

    @Schema(description = "分类编码", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotBlank(message = "分类编码不能为空")
    @Size(max = 30, message = "分类编码长度不能超过 30 个字符")
    private String code;

    @Schema(description = "排序号")
    private Integer sort;

    @Schema(description = "状态", example = "1")
    private Integer status;

}
