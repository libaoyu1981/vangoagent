package cn.iocoder.yudao.module.mdm.controller.admin.tank.vo;

import cn.idev.excel.annotation.ExcelProperty;
import cn.iocoder.yudao.framework.excel.core.annotations.DictFormat;
import cn.iocoder.yudao.framework.excel.core.convert.DictConvert;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@AllArgsConstructor
@NoArgsConstructor
public class TankImportExcelVO {

    @ExcelProperty("油罐编码")
    private String tankCode;

    @ExcelProperty("油罐名称")
    private String tankName;

    @ExcelProperty("油站编码")
    private String stationCode;

    @ExcelProperty("油品编码")
    private String oilCode;

    @ExcelProperty("容量（升）")
    private Integer capacity;

    @ExcelProperty("安全下限（升）")
    private Integer safetyLowerLimit;

    @ExcelProperty(value = "状态", converter = DictConvert.class)
    @DictFormat("common_status")
    private Integer status;

}
