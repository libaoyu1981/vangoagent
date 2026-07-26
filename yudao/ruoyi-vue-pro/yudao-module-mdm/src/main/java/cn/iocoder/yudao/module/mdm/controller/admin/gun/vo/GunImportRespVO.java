package cn.iocoder.yudao.module.mdm.controller.admin.gun.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Builder;
import lombok.Data;

import java.util.List;
import java.util.Map;

@Schema(description = "管理后台 - 油枪导入 Response VO")
@Data
@Builder
public class GunImportRespVO {

    @Schema(description = "创建成功的油枪编码数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> createGunCodes;

    @Schema(description = "更新成功的油枪编码数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> updateGunCodes;

    @Schema(description = "导入失败的油枪集合，key 为油枪编码，value 为失败原因", requiredMode = Schema.RequiredMode.REQUIRED)
    private Map<String, String> failureGunCodes;

}
