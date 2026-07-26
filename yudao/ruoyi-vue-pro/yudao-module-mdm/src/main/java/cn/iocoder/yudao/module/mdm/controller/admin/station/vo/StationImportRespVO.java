package cn.iocoder.yudao.module.mdm.controller.admin.station.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Builder;
import lombok.Data;

import java.util.List;
import java.util.Map;

@Schema(description = "管理后台 - 加油站导入 Response VO")
@Data
@Builder
public class StationImportRespVO {

    @Schema(description = "创建成功的油站编码数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> createStationCodes;

    @Schema(description = "更新成功的油站编码数组", requiredMode = Schema.RequiredMode.REQUIRED)
    private List<String> updateStationCodes;

    @Schema(description = "导入失败的油站集合，key 为油站编码，value 为失败原因", requiredMode = Schema.RequiredMode.REQUIRED)
    private Map<String, String> failureStationCodes;

}
