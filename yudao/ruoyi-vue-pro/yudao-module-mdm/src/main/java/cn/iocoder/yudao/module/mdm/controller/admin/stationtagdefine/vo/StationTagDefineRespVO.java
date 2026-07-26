package cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo;

import cn.idev.excel.annotation.ExcelProperty;
import cn.iocoder.yudao.framework.excel.core.annotations.DictFormat;
import cn.iocoder.yudao.framework.excel.core.convert.DictConvert;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

import java.time.LocalDateTime;

@Schema(description = "管理后台 - 标签定义 Response VO")
@Data
public class StationTagDefineRespVO {

    @ExcelProperty("编号")
    private Long id;

    @ExcelProperty("所属分类ID")
    private Long categoryId;

    @ExcelProperty("分类名称")
    private String categoryName;

    @ExcelProperty("标签键")
    private String tagKey;

    @ExcelProperty("标签名称")
    private String tagName;

    @ExcelProperty("数据类型")
    private String dataType;

    @ExcelProperty("枚举选项JSON")
    private String enumOptions;

    @ExcelProperty("单位")
    private String unit;

    @ExcelProperty("描述")
    private String description;

    @ExcelProperty("排序号")
    private Integer sort;

    @ExcelProperty(value = "状态", converter = DictConvert.class)
    @DictFormat("common_status")
    private Integer status;

    @ExcelProperty("创建时间")
    private LocalDateTime createTime;

}
