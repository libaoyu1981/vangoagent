package cn.iocoder.yudao.module.mdm.controller.admin.shift.vo;

import cn.idev.excel.annotation.ExcelProperty;
import io.swagger.v3.oas.annotations.media.Schema;
import lombok.Data;

import java.time.LocalDate;
import java.time.LocalDateTime;

@Schema(description = "管理后台 - 班次 Response VO")
@Data
public class ShiftRespVO {

    @ExcelProperty("编号")
    private Long id;

    @ExcelProperty("班次编码")
    private String shiftCode;

    @ExcelProperty("班次名称")
    private String shiftName;

    @ExcelProperty("交投零管名称")
    private String jtglName;

    @ExcelProperty("开始时间")
    private String startTime;

    @ExcelProperty("结束时间")
    private String endTime;

    @ExcelProperty("营业日期")
    private LocalDate businessDate;

    @ExcelProperty("创建时间")
    private LocalDateTime createTime;

}
