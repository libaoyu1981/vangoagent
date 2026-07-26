package cn.iocoder.yudao.module.mdm.controller.admin.station.vo;

import io.swagger.v3.oas.annotations.media.Schema;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

import java.math.BigDecimal;

@Schema(description = "管理后台 - 加油站创建/修改 Request VO")
@Data
public class StationSaveReqVO {

    @Schema(description = "编号", example = "1")
    private Long id;

    @Schema(description = "油站编码（中石化8位）", requiredMode = Schema.RequiredMode.REQUIRED, example = "33153159")
    @NotBlank(message = "油站编码不能为空")
    @Size(max = 8, message = "油站编码长度不能超过 8 个字符")
    private String stationCode;

    @Schema(description = "标准全称", requiredMode = Schema.RequiredMode.REQUIRED)
    @NotBlank(message = "标准全称不能为空")
    @Size(max = 200, message = "标准全称长度不能超过 200 个字符")
    private String fullName;

    @Schema(description = "标准简称")
    @Size(max = 100, message = "标准简称长度不能超过 100 个字符")
    private String shortName;

    @Schema(description = "系统简称")
    @Size(max = 100, message = "系统简称长度不能超过 100 个字符")
    private String systemShortName;

    @Schema(description = "交投零管名称")
    @Size(max = 200, message = "交投零管名称长度不能超过 200 个字符")
    private String jtglName;

    @Schema(description = "所属片区编码")
    @Size(max = 20, message = "所属片区编码长度不能超过 20 个字符")
    private String areaCode;

    @Schema(description = "高速公路名称")
    @Size(max = 100, message = "高速公路名称长度不能超过 100 个字符")
    private String highwayName;

    @Schema(description = "油站类型: 1=加油 2=加气 3=加氢 4=综合", example = "1")
    private Integer stationType;

    @Schema(description = "1=服务区 2=停车区", example = "1")
    private Integer serviceAreaType;

    @Schema(description = "经度")
    private BigDecimal longitude;

    @Schema(description = "纬度")
    private BigDecimal latitude;

    @Schema(description = "状态: 0=停用 1=启用", example = "1")
    private Integer status;

}
