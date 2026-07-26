package cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(description = "管理后台 - 订单映射精简 Response VO")
@Data
public class OrderMappingSimpleRespVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "统一订单号")
    private String unifiedOrderId;

    @Schema(description = "来源系统")
    private String sourceSystem;

    @Schema(description = "原始订单号")
    private String originalOrderNo;

}
