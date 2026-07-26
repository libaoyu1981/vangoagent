package cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Builder;
import lombok.Data;

import java.util.List;
import java.util.Map;

@Schema(description = "管理后台 - 订单映射导入 Response VO")
@Data
@Builder
public class OrderMappingImportRespVO {

    @Schema(description = "创建成功的统一订单号数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> createUnifiedOrderIds;

    @Schema(description = "更新成功的统一订单号数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> updateUnifiedOrderIds;

    @Schema(description = "导入失败的订单映射集合，key 为统一订单号，value 为失败原因", requiredMode = Schema.RequiredMode.REQUIRED)
    private Map<String, String> failureUnifiedOrderIds;

}
