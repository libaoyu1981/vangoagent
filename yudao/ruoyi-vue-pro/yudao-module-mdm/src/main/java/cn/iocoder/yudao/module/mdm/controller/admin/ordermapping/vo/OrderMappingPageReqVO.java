package cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo;

import cn.iocoder.yudao.framework.common.pojo.PageParam;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;
import lombok.EqualsAndHashCode;
import org.springframework.format.annotation.DateTimeFormat;

import java.time.LocalDateTime;

import static cn.iocoder.yudao.framework.common.util.date.DateUtils.FORMAT_YEAR_MONTH_DAY_HOUR_MINUTE_SECOND;

@Schema(description = "管理后台 - 订单映射分页查询 Request VO")
@Data
@EqualsAndHashCode(callSuper = true)
public class OrderMappingPageReqVO extends PageParam {

    @Schema(description = "统一订单号")
    private String unifiedOrderId;
    @Schema(description = "来源系统")
    private String sourceSystem;
    @Schema(description = "订单类型")
    private String orderType;

    @Schema(description = "交易时间范围")
    @DateTimeFormat(pattern = FORMAT_YEAR_MONTH_DAY_HOUR_MINUTE_SECOND)
    private LocalDateTime[] transactionTime;

}
