package cn.iocoder.yudao.module.mdm.controller.admin.tank.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

@Schema(description = "管理后台 - 油罐创建/修改 Request VO")
@Data
public class TankSaveReqVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "油罐编码", requiredMode = Schema.RequiredMode.REQUIRED, example = "33153159T01")
    @NotBlank(message = "油罐编码不能为空")
    @Size(max = 15, message = "油罐编码长度不能超过 15 个字符")
    private String tankCode;

    @Schema(description = "油罐名称")
    @Size(max = 100, message = "油罐名称长度不能超过 100 个字符")
    private String tankName;

    @Schema(description = "油站编码", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotBlank(message = "油站编码不能为空")
    @Size(max = 8, message = "油站编码长度不能超过 8 个字符")
    private String stationCode;

    @Schema(description = "油品编码")
    @Size(max = 8, message = "油品编码长度不能超过 8 个字符")
    private String oilCode;

    @Schema(description = "容量（升）")
    private Integer capacity;

    @Schema(description = "安全下限（升）")
    private Integer safetyLowerLimit;

    @Schema(description = "状态", example = "1")
    private Integer status;

}
