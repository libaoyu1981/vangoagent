package cn.iocoder.yudao.module.mdm.controller.admin.shift.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Builder;
import lombok.Data;

import java.util.List;
import java.util.Map;

@Schema(description = "管理后台 - 班次导入 Response VO")
@Data
@Builder
public class ShiftImportRespVO {

    @Schema(description = "创建成功的班次编码数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> createShiftCodes;

    @Schema(description = "更新成功的班次编码数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> updateShiftCodes;

    @Schema(description = "导入失败的班次集合，key 为班次编码，value 为失败原因", requiredMode = Schema.RequiredMode.REQUIRED)
    private Map<String, String> failureShiftCodes;

}
