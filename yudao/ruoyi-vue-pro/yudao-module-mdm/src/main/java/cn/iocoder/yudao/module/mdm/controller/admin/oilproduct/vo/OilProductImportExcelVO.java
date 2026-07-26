package cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo;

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
public class OilProductImportExcelVO {

    @ExcelProperty("油品编码")
    private String oilCode;

    @ExcelProperty("标准名称")
    private String standardName;

    @ExcelProperty("油品类别")
    private String category;

    @ExcelProperty("交投零管名称")
    private String jtglName;

    @ExcelProperty("SAP名称")
    private String sapName;

    @ExcelProperty("排放标准")
    private String emissionStandard;

    @ExcelProperty(value = "状态", converter = DictConvert.class)
    @DictFormat("common_status")
    private Integer status;

}
