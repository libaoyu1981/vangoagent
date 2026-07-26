package cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Builder;
import lombok.Data;

import java.util.List;
import java.util.Map;

@Schema(description = "管理后台 - 标签定义导入 Response VO")
@Data
@Builder
public class StationTagDefineImportRespVO {

    @Schema(description = "创建成功的标签键数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> createTagKeys;

    @Schema(description = "更新成功的标签键数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> updateTagKeys;

    @Schema(description = "导入失败的标签定义集合，key 为标签键，value 为失败原因", requiredMode = Schema.RequiredMode.REQUIRED)
    private Map<String, String> failureTagKeys;

}
