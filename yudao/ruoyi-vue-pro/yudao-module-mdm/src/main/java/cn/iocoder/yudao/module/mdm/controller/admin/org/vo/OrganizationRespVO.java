package cn.iocoder.yudao.module.mdm.controller.admin.org.vo;

import cn.idev.excel.annotation.ExcelProperty;
import cn.iocoder.yudao.framework.excel.core.annotations.DictFormat;
import cn.iocoder.yudao.framework.excel.core.convert.DictConvert;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

import java.time.LocalDateTime;

@Schema(description = "管理后台 - 组织机构 Response VO")
@Data
public class OrganizationRespVO {

    @ExcelProperty("编号")
    @Schema(description = "编号", example = "1")
    private Long id;

    @ExcelProperty("组织编码")
    @Schema(description = "组织编码", example = "JT34010000")
    private String code;

    @ExcelProperty("组织名称")
    @Schema(description = "组织名称", example = "浙江交投高速公路油品销售有限公司")
    private String name;

    @ExcelProperty(value = "层级", converter = DictConvert.class)
    @DictFormat("mdm_org_level")
    @Schema(description = "层级", example = "1")
    private Integer level;

    @ExcelProperty("上级ID")
    @Schema(description = "上级ID", example = "0")
    private Long parentId;

    @ExcelProperty("上级编码")
    @Schema(description = "上级编码")
    private String parentCode;

    @ExcelProperty("SAP编码")
    @Schema(description = "SAP编码")
    private String sapCode;

    @ExcelProperty("石化报表名称")
    @Schema(description = "石化报表名称")
    private String sinopecName;

    @ExcelProperty(value = "状态", converter = DictConvert.class)
    @DictFormat("common_status")
    @Schema(description = "状态", example = "1")
    private Integer status;

    @ExcelProperty("排序号")
    @Schema(description = "排序号", example = "0")
    private Integer sort;

    @ExcelProperty("创建时间")
    @Schema(description = "创建时间")
    private LocalDateTime createTime;

}
