package cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.Data;

@Schema(description = "管理后台 - 标签定义创建/修改 Request VO")
@Data
public class StationTagDefineSaveReqVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "所属分类ID", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotNull(message = "所属分类不能为空")
    private Long categoryId;

    @Schema(description = "标签键（唯一）", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotBlank(message = "标签键不能为空")
    @Size(max = 50, message = "标签键长度不能超过 50 个字符")
    private String tagKey;

    @Schema(description = "标签名称", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotBlank(message = "标签名称不能为空")
    @Size(max = 100, message = "标签名称长度不能超过 100 个字符")
    private String tagName;

    @Schema(description = "数据类型: string/number/boolean/date/enum", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotBlank(message = "数据类型不能为空")
    private String dataType;

    @Schema(description = "枚举选项JSON（dataType=enum时）")
    private String enumOptions;

    @Schema(description = "单位")
    @Size(max = 20, message = "单位长度不能超过 20 个字符")
    private String unit;

    @Schema(description = "描述")
    @Size(max = 500, message = "描述长度不能超过 500 个字符")
    private String description;

    @Schema(description = "排序号")
    private Integer sort;

    @Schema(description = "状态", example = "1")
    private Integer status;

}
