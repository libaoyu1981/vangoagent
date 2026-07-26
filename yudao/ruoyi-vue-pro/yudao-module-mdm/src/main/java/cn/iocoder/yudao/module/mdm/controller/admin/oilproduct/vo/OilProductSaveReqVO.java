package cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

@Schema(description = "管理后台 - 油品创建/修改 Request VO")
@Data
public class OilProductSaveReqVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "油品编码（中石化）", requiredMode = Schema.RequiredMode.REQUIRED, example = "60518722")
    @NotBlank(message = "油品编码不能为空")
    @Size(max = 8, message = "油品编码长度不能超过 8 个字符")
    private String oilCode;

    @Schema(description = "标准名称", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotBlank(message = "标准名称不能为空")
    @Size(max = 100, message = "标准名称长度不能超过 100 个字符")
    private String standardName;

    @Schema(description = "油品类别", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotBlank(message = "油品类别不能为空")
    @Size(max = 50, message = "油品类别长度不能超过 50 个字符")
    private String category;

    @Schema(description = "交投零管名称")
    @Size(max = 100, message = "交投零管名称长度不能超过 100 个字符")
    private String jtglName;

    @Schema(description = "SAP名称")
    @Size(max = 100, message = "SAP名称长度不能超过 100 个字符")
    private String sapName;

    @Schema(description = "排放标准")
    @Size(max = 20, message = "排放标准长度不能超过 20 个字符")
    private String emissionStandard;

    @Schema(description = "状态", example = "1")
    private Integer status;

}
