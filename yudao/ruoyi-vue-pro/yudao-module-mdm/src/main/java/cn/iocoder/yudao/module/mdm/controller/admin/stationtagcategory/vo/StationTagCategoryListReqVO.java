package cn.iocoder.yudao.module.mdm.controller.admin.stationtagcategory.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(description = "管理后台 - 标签分类列表查询 Request VO")
@Data
public class StationTagCategoryListReqVO {

    @Schema(description = "分类名称")
    private String name;

    @Schema(description = "状态")
    private Integer status;

}
