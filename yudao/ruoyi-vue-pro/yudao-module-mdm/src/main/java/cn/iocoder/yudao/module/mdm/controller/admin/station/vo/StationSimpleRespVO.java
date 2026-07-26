package cn.iocoder.yudao.module.mdm.controller.admin.station.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(description = "管理后台 - 加油站精简 Response VO")
@Data
public class StationSimpleRespVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "油站编码")
    private String stationCode;

    @Schema(description = "标准全称")
    private String fullName;

    @Schema(description = "标准简称")
    private String shortName;

}
