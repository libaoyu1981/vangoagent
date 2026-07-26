package cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(description = "管理后台 - 标签定义精简 Response VO")
@Data
public class StationTagDefineSimpleRespVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "标签键")
    private String tagKey;

    @Schema(description = "标签名称")
    private String tagName;

    @Schema(description = "所属分类ID")
    private Long categoryId;

}
