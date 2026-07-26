package cn.iocoder.yudao.module.mdm.controller.admin.stationtagvalue.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(description = "管理后台 - 标签值项 VO")
@Data
public class StationTagValueItemVO {

    @Schema(description = "标签定义ID")
    private Long tagId;
    @Schema(description = "标签键")
    private String tagKey;
    @Schema(description = "标签名称")
    private String tagName;
    @Schema(description = "数据类型")
    private String dataType;
    @Schema(description = "枚举选项JSON")
    private String enumOptions;
    @Schema(description = "单位")
    private String unit;
    @Schema(description = "标签值")
    private String tagValue;
    @Schema(description = "分类ID")
    private Long categoryId;
    @Schema(description = "分类名称")
    private String categoryName;

}
