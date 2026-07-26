package cn.iocoder.yudao.module.mdm.controller.admin.tank.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(description = "管理后台 - 油罐精简 Response VO")
@Data
public class TankSimpleRespVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "油罐编码")
    private String tankCode;

    @Schema(description = "油罐名称")
    private String tankName;

    @Schema(description = "油站编码")
    private String stationCode;

}
