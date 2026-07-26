package cn.iocoder.yudao.module.mdm.controller.admin.gun.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(description = "管理后台 - 油枪精简 Response VO")
@Data
public class GunSimpleRespVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "油枪编码")
    private String gunCode;

    @Schema(description = "油枪序号")
    private String gunSeq;

    @Schema(description = "油站编码")
    private String stationCode;

}
