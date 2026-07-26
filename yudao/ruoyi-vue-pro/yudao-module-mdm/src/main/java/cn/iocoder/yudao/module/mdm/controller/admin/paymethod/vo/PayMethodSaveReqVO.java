package cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

@Schema(description = "管理后台 - 支付方式创建/修改 Request VO")
@Data
public class PayMethodSaveReqVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "支付编码", requiredMode = Schema.RequiredMode.REQUIRED, example = "PAY_001")
    @NotBlank(message = "支付编码不能为空")
    @Size(max = 10, message = "支付编码长度不能超过 10 个字符")
    private String payCode;

    @Schema(description = "支付名称", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotBlank(message = "支付名称不能为空")
    @Size(max = 50, message = "支付名称长度不能超过 50 个字符")
    private String payName;

    @Schema(description = "一级分类")
    @Size(max = 50, message = "一级分类长度不能超过 50 个字符")
    private String categoryLevel1;

    @Schema(description = "对账编码")
    @Size(max = 20, message = "对账编码长度不能超过 20 个字符")
    private String reconcileCode;

    @Schema(description = "交投零管油品名称")
    @Size(max = 50, message = "交投零管油品名称长度不能超过 50 个字符")
    private String jtglOilName;

    @Schema(description = "交投零管非油品名称")
    @Size(max = 50, message = "交投零管非油品名称长度不能超过 50 个字符")
    private String jtglNonOilName;

    @Schema(description = "状态", example = "1")
    private Integer status;

}
