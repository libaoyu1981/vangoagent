package cn.iocoder.yudao.module.mdm.controller.admin.shift.vo;

import cn.idev.excel.annotation.ExcelProperty;
import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

import java.time.LocalDate;

@Data
@Builder
@AllArgsConstructor
@NoArgsConstructor
public class ShiftImportExcelVO {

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

}
