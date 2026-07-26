package cn.iocoder.yudao.module.mdm.controller.admin.shift.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

@Schema(description = "管理后台 - 班次精简 Response VO")
@Data
public class ShiftSimpleRespVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "班次编码")
    private String shiftCode;

    @Schema(description = "班次名称")
    private String shiftName;

}
