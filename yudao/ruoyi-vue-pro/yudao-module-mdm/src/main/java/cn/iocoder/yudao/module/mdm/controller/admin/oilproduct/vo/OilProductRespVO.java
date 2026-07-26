package cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo;

import cn.idev.excel.annotation.ExcelProperty;
import cn.iocoder.yudao.framework.excel.core.annotations.DictFormat;
import cn.iocoder.yudao.framework.excel.core.convert.DictConvert;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

import java.time.LocalDateTime;

@Schema(description = "管理后台 - 油品 Response VO")
@Data
public class OilProductRespVO {

    @ExcelProperty("编号")
    private Long id;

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

    @ExcelProperty("创建时间")
    private LocalDateTime createTime;

}
