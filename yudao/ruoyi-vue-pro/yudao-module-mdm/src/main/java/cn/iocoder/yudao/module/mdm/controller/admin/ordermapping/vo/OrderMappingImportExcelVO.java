package cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo;

import cn.idev.excel.annotation.ExcelProperty;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.LocalDateTime;

@Data
@Builder
@AllArgsConstructor
@NoArgsConstructor
public class OrderMappingImportExcelVO {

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

}
