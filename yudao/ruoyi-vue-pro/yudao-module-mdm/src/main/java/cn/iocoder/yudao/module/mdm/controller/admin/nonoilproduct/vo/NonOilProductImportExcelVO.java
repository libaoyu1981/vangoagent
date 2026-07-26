package cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo;

import cn.idev.excel.annotation.ExcelProperty;
import cn.iocoder.yudao.framework.excel.core.annotations.DictFormat;
import cn.iocoder.yudao.framework.excel.core.convert.DictConvert;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.math.BigDecimal;

@Data
@Builder
@AllArgsConstructor
@NoArgsConstructor
public class NonOilProductImportExcelVO {

    @ExcelProperty("商品条码")
    private String barcode;

    @ExcelProperty("商品名称")
    private String productName;

    @ExcelProperty("一级分类")
    private String categoryLevel1;

    @ExcelProperty("二级分类")
    private String categoryLevel2;

    @ExcelProperty("三级分类")
    private String categoryLevel3;

    @ExcelProperty("单位")
    private String unit;

    @ExcelProperty("税率")
    private BigDecimal taxRate;

    @ExcelProperty(value = "状态", converter = DictConvert.class)
    @DictFormat("common_status")
    private Integer status;

}
