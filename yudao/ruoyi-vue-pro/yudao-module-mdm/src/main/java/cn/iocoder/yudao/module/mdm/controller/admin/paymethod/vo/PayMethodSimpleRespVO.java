package cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(description = "管理后台 - 支付方式精简 Response VO")
@Data
public class PayMethodSimpleRespVO {

    @Schema(description = "编号")
    private Long id;
    @Schema(description = "支付编码")
    private String payCode;
    @Schema(description = "支付名称")
    private String payName;

}
