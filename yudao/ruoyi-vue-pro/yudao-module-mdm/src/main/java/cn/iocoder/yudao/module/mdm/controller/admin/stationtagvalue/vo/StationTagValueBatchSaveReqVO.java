package cn.iocoder.yudao.module.mdm.controller.admin.stationtagvalue.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import lombok.Data;

import java.util.List;

@Schema(description = "管理后台 - 标签值批量保存 Request VO")
@Data
public class StationTagValueBatchSaveReqVO {

    @Schema(description = "油站编码", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotBlank(message = "油站编码不能为空")
    @Size(max = 8, message = "油站编码长度不能超过 8 个字符")
    private String stationCode;

    @Schema(description = "标签值列表", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotEmpty(message = "标签值列表不能为空")
    @Valid
    private List<TagItem> tags;

    @Data
    public static class TagItem {

        @Schema(description = "标签定义ID", requiredMode = Schema.RequiredMode.REQUIRED)
        @NotNull(message = "标签定义ID不能为空")
        private Long tagId;

        @Schema(description = "标签值")
        private String tagValue;

    }

}
