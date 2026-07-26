package cn.iocoder.yudao.module.mdm.controller.admin.stationtagcategory.vo;

import cn.idev.excel.annotation.ExcelProperty;
import cn.iocoder.yudao.framework.excel.core.annotations.DictFormat;
import cn.iocoder.yudao.framework.excel.core.convert.DictConvert;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

import java.time.LocalDateTime;

@Schema(description = "管理后台 - 标签分类 Response VO")
@Data
public class StationTagCategoryRespVO {

    @ExcelProperty("编号")
    @Schema(description = "编号")
    private Long id;

    @ExcelProperty("分类名称")
    @Schema(description = "分类名称")
    private String name;

    @ExcelProperty("分类编码")
    @Schema(description = "分类编码")
    private String code;

    @ExcelProperty("排序号")
    @Schema(description = "排序号")
    private Integer sort;

    @ExcelProperty(value = "状态", converter = DictConvert.class)
    @DictFormat("common_status")
    @Schema(description = "状态")
    private Integer status;

    @ExcelProperty("创建时间")
    @Schema(description = "创建时间")
    private LocalDateTime createTime;

}
