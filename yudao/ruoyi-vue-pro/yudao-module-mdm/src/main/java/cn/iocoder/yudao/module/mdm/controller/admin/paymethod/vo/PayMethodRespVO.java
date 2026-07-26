package cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo;

import cn.idev.excel.annotation.ExcelProperty;
import cn.iocoder.yudao.framework.excel.core.annotations.DictFormat;
import cn.iocoder.yudao.framework.excel.core.convert.DictConvert;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

import java.time.LocalDateTime;

@Schema(description = "管理后台 - 支付方式 Response VO")
@Data
public class PayMethodRespVO {

    @ExcelProperty("编号")
    private Long id;

    @ExcelProperty("支付编码")
    private String payCode;

    @ExcelProperty("支付名称")
    private String payName;

    @ExcelProperty("一级分类")
    private String categoryLevel1;

    @ExcelProperty("对账编码")
    private String reconcileCode;

    @ExcelProperty("交投零管油品名称")
    private String jtglOilName;

    @ExcelProperty("交投零管非油品名称")
    private String jtglNonOilName;

    @ExcelProperty(value = "状态", converter = DictConvert.class)
    @DictFormat("common_status")
    private Integer status;

    @ExcelProperty("创建时间")
    private LocalDateTime createTime;

}
