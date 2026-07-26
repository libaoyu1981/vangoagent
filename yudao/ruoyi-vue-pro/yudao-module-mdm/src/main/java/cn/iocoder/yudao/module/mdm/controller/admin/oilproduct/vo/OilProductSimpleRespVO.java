package cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(description = "管理后台 - 油品精简 Response VO")
@Data
public class OilProductSimpleRespVO {

    @Schema(description = "编号")
    private Long id;
    @Schema(description = "油品编码")
    private String oilCode;
    @Schema(description = "标准名称")
    private String standardName;

}
