package cn.iocoder.yudao.module.mdm.controller.admin.tank.vo;

import cn.iocoder.yudao.framework.common.pojo.PageParam;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;
import lombok.EqualsAndHashCode;

@Schema(description = "管理后台 - 油罐分页查询 Request VO")
@Data
@EqualsAndHashCode(callSuper = true)
public class TankPageReqVO extends PageParam {

    @Schema(description = "油罐编码")
    private String tankCode;
    @Schema(description = "油站编码")
    private String stationCode;
    @Schema(description = "油品编码")
    private String oilCode;
    @Schema(description = "状态")
    private Integer status;

}
