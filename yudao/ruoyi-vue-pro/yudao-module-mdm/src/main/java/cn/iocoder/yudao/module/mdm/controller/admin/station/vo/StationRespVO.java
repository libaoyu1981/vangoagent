package cn.iocoder.yudao.module.mdm.controller.admin.station.vo;

import cn.idev.excel.annotation.ExcelProperty;
import cn.iocoder.yudao.framework.excel.core.annotations.DictFormat;
import cn.iocoder.yudao.framework.excel.core.convert.DictConvert;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

@Schema(description = "管理后台 - 加油站 Response VO")
@Data
public class StationRespVO {

    @ExcelProperty("编号")
    private Long id;

    @ExcelProperty("油站编码")
    private String stationCode;

    @ExcelProperty("标准全称")
    private String fullName;

    @ExcelProperty("标准简称")
    private String shortName;

    @ExcelProperty("系统简称")
    private String systemShortName;

    @ExcelProperty("交投零管名称")
    private String jtglName;

    @ExcelProperty("所属片区编码")
    private String areaCode;

    @ExcelProperty("高速公路名称")
    private String highwayName;

    @ExcelProperty(value = "油站类型", converter = DictConvert.class)
    @DictFormat("mdm_station_type")
    private Integer stationType;

    @ExcelProperty(value = "服务区类型", converter = DictConvert.class)
    @DictFormat("mdm_service_area_type")
    private Integer serviceAreaType;

    @ExcelProperty("经度")
    private BigDecimal longitude;

    @ExcelProperty("纬度")
    private BigDecimal latitude;

    @ExcelProperty(value = "状态", converter = DictConvert.class)
    @DictFormat("common_status")
    private Integer status;

    @ExcelProperty("创建时间")
    private LocalDateTime createTime;

}
