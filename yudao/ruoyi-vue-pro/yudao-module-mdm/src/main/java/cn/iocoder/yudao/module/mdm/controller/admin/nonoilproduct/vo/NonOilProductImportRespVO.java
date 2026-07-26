package cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Builder;
import lombok.Data;

import java.util.List;
import java.util.Map;

@Schema(description = "管理后台 - 非油品导入 Response VO")
@Data
@Builder
public class NonOilProductImportRespVO {

    @Schema(description = "创建成功的商品条码数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> createBarcodes;

    @Schema(description = "更新成功的商品条码数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> updateBarcodes;

    @Schema(description = "导入失败的非油品集合，key 为商品条码，value 为失败原因", requiredMode = Schema.RequiredMode.REQUIRED)
    private Map<String, String> failureBarcodes;

}
