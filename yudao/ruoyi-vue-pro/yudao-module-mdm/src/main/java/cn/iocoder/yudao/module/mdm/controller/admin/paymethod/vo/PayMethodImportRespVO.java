package cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Builder;
import lombok.Data;

import java.util.List;
import java.util.Map;

@Schema(description = "管理后台 - 支付方式导入 Response VO")
@Data
@Builder
public class PayMethodImportRespVO {

    @Schema(description = "创建成功的支付编码数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> createPayCodes;

    @Schema(description = "更新成功的支付编码数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> updatePayCodes;

    @Schema(description = "导入失败的支付方式集合，key 为支付编码，value 为失败原因", requiredMode = Schema.RequiredMode.REQUIRED)
    private Map<String, String> failurePayCodes;

}
