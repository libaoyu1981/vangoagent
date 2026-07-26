package cn.iocoder.yudao.module.mdm.controller.admin.station.vo;

import cn.iocoder.yudao.framework.common.pojo.PageParam;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;
import lombok.EqualsAndHashCode;
import org.springframework.format.annotation.DateTimeFormat;

import java.time.LocalDateTime;

import static cn.iocoder.yudao.framework.common.util.date.DateUtils.FORMAT_YEAR_MONTH_DAY_HOUR_MINUTE_SECOND;

@Schema(description = "管理后台 - 加油站分页查询 Request VO")
@Data
@EqualsAndHashCode(callSuper = true)
public class StationPageReqVO extends PageParam {

    @Schema(description = "油站编码")
    private String stationCode;

    @Schema(description = "标准全称")
    private String fullName;

    @Schema(description = "所属片区编码")
    private String areaCode;

    @Schema(description = "油站类型")
    private Integer stationType;

    @Schema(description = "状态")
    private Integer status;

    @Schema(description = "创建时间")
    @DateTimeFormat(pattern = FORMAT_YEAR_MONTH_DAY_HOUR_MINUTE_SECOND)
    private LocalDateTime[] createTime;

}
