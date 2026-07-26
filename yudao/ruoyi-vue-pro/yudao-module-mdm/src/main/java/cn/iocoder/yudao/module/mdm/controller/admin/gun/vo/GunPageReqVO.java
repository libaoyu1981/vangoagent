package cn.iocoder.yudao.module.mdm.controller.admin.gun.vo;

import cn.iocoder.yudao.framework.common.pojo.PageParam;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;
import lombok.EqualsAndHashCode;

@Schema(description = "管理后台 - 油枪分页查询 Request VO")
@Data
@EqualsAndHashCode(callSuper = true)
public class GunPageReqVO extends PageParam {

    @Schema(description = "油枪编码")
    private String gunCode;
    @Schema(description = "油站编码")
    private String stationCode;
    @Schema(description = "油品编码")
    private String oilCode;
    @Schema(description = "状态")
    private Integer status;

}
