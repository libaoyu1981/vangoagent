package cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Builder;
import lombok.Data;

import java.util.List;
import java.util.Map;

@Schema(description = "管理后台 - 油品导入 Response VO")
@Data
@Builder
public class OilProductImportRespVO {

    @Schema(description = "创建成功的油品编码数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> createOilCodes;

    @Schema(description = "更新成功的油品编码数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> updateOilCodes;

    @Schema(description = "导入失败的油品集合，key 为油品编码，value 为失败原因", requiredMode = Schema.RequiredMode.REQUIRED)
    private Map<String, String> failureOilCodes;

}
