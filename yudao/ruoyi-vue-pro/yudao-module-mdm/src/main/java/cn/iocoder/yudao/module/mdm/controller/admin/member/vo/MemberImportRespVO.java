package cn.iocoder.yudao.module.mdm.controller.admin.member.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Builder;
import lombok.Data;

import java.util.List;
import java.util.Map;

@Schema(description = "管理后台 - 会员导入 Response VO")
@Data
@Builder
public class MemberImportRespVO {

    @Schema(description = "创建成功的客户编号数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> createCustomerIds;

    @Schema(description = "更新成功的客户编号数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> updateCustomerIds;

    @Schema(description = "导入失败的会员集合，key 为客户编号，value 为失败原因", requiredMode = Schema.RequiredMode.REQUIRED)
    private Map<String, String> failureCustomerIds;

}
