package cn.iocoder.yudao.module.mdm.controller.admin.tank.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Builder;
import lombok.Data;

import java.util.List;
import java.util.Map;

@Schema(description = "管理后台 - 油罐导入 Response VO")
@Data
@Builder
public class TankImportRespVO {

    @Schema(description = "创建成功的油罐编码数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> createTankCodes;

    @Schema(description = "更新成功的油罐编码数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> updateTankCodes;

    @Schema(description = "导入失败的油罐集合，key 为油罐编码，value 为失败原因", requiredMode = Schema.RequiredMode.REQUIRED)
    private Map<String, String> failureTankCodes;

}
