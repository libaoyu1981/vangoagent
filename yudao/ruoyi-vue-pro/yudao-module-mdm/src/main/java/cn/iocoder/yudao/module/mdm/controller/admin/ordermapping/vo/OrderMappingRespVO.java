package cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo;

import cn.idev.excel.annotation.ExcelProperty;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

import java.time.LocalDateTime;

@Schema(description = "管理后台 - 订单映射 Response VO")
@Data
public class OrderMappingRespVO {

    @ExcelProperty("编号")
    private Long id;

    @ExcelProperty("统一订单号")
    private String unifiedOrderId;

    @ExcelProperty("来源系统")
    private String sourceSystem;

    @ExcelProperty("原始订单号")
    private String originalOrderNo;

    @ExcelProperty("订单类型")
    private String orderType;

    @ExcelProperty("交易时间")
    private LocalDateTime transactionTime;

    @ExcelProperty("石化交易流水号")
    private String sinopecTxnSeq;

    @ExcelProperty("创建时间")
    private LocalDateTime createTime;

}
