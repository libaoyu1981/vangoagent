package cn.iocoder.yudao.module.mdm.controller.admin.stationtagcategory.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(description = "管理后台 - 标签分类精简 Response VO")
@Data
public class StationTagCategorySimpleRespVO {

    @Schema(description = "编号")
    private Long id;
    @Schema(description = "分类名称")
    private String name;
    @Schema(description = "分类编码")
    private String code;

}
