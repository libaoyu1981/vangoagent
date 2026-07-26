package cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

import java.time.LocalDateTime;

@Schema(description = "管理后台 - 订单映射创建/修改 Request VO")
@Data
public class OrderMappingSaveReqVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "统一订单号", requiredMode = Schema.RequiredMode.REQUIRED, example = "ORD_JT_20260214_000001")
    @NotBlank(message = "统一订单号不能为空")
    @Size(max = 30, message = "统一订单号长度不能超过 30 个字符")
    private String unifiedOrderId;

    @Schema(description = "来源系统", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotBlank(message = "来源系统不能为空")
    @Size(max = 20, message = "来源系统长度不能超过 20 个字符")
    private String sourceSystem;

    @Schema(description = "原始订单号")
    @Size(max = 30, message = "原始订单号长度不能超过 30 个字符")
    private String originalOrderNo;

    @Schema(description = "订单类型")
    @Size(max = 20, message = "订单类型长度不能超过 20 个字符")
    private String orderType;

    @Schema(description = "交易时间")
    private LocalDateTime transactionTime;

    @Schema(description = "石化交易流水号")
    @Size(max = 20, message = "石化交易流水号长度不能超过 20 个字符")
    private String sinopecTxnSeq;

}
