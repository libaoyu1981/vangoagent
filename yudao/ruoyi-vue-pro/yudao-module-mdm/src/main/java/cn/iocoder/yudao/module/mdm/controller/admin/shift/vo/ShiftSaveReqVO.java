package cn.iocoder.yudao.module.mdm.controller.admin.shift.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

import java.time.LocalDate;

@Schema(description = "管理后台 - 班次创建/修改 Request VO")
@Data
public class ShiftSaveReqVO {

    @Schema(description = "编号")
    private Long id;

    @Schema(description = "班次编码", requiredMode = Schema.RequiredMode.REQUIRED, example = "2026021401")
    @NotBlank(message = "班次编码不能为空")
    @Size(max = 12, message = "班次编码长度不能超过 12 个字符")
    private String shiftCode;

    @Schema(description = "班次名称")
    @Size(max = 50, message = "班次名称长度不能超过 50 个字符")
    private String shiftName;

    @Schema(description = "交投零管名称")
    @Size(max = 20, message = "交投零管名称长度不能超过 20 个字符")
    private String jtglName;

    @Schema(description = "开始时间 HH:mm:ss")
    @Size(max = 8, message = "开始时间长度不能超过 8 个字符")
    private String startTime;

    @Schema(description = "结束时间 HH:mm:ss")
    @Size(max = 8, message = "结束时间长度不能超过 8 个字符")
    private String endTime;

    @Schema(description = "营业日期")
    private LocalDate businessDate;

}
