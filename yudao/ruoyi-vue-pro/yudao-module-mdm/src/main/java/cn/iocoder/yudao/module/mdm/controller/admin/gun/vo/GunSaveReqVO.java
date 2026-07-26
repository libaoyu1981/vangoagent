package cn.iocoder.yudao.module.mdm.controller.admin.gun.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

@Schema(description = "管理后台 - 油枪创建/修改 Request VO")
@Data
public class GunSaveReqVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "油枪编码", requiredMode = Schema.RequiredMode.REQUIRED, example = "33153159G08")
    @NotBlank(message = "油枪编码不能为空")
    @Size(max = 15, message = "油枪编码长度不能超过 15 个字符")
    private String gunCode;

    @Schema(description = "油枪序号")
    @Size(max = 2, message = "油枪序号长度不能超过 2 个字符")
    private String gunSeq;

    @Schema(description = "油站编码", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotBlank(message = "油站编码不能为空")
    @Size(max = 8, message = "油站编码长度不能超过 8 个字符")
    private String stationCode;

    @Schema(description = "油罐编码")
    @Size(max = 15, message = "油罐编码长度不能超过 15 个字符")
    private String tankCode;

    @Schema(description = "油品编码")
    @Size(max = 8, message = "油品编码长度不能超过 8 个字符")
    private String oilCode;

    @Schema(description = "交投零管名称")
    @Size(max = 20, message = "交投零管名称长度不能超过 20 个字符")
    private String jtglName;

    @Schema(description = "状态", example = "1")
    private Integer status;

}
