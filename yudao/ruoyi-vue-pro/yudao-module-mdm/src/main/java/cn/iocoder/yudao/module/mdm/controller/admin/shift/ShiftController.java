package cn.iocoder.yudao.module.mdm.controller.admin.shift;

import cn.iocoder.yudao.framework.apilog.core.annotation.ApiAccessLog;
import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.framework.common.pojo.PageParam;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.framework.excel.core.util.ExcelUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.shift.vo.*;
import cn.iocoder.yudao.module.mdm.convert.shift.ShiftConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.shift.ShiftDO;
import cn.iocoder.yudao.module.mdm.service.shift.ShiftService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.annotation.Resource;
import jakarta.servlet.http.HttpServletResponse;
import jakarta.validation.Valid;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;

import java.io.IOException;
import java.time.LocalDate;
import java.util.Arrays;
import java.util.List;

import static cn.iocoder.yudao.framework.apilog.core.enums.OperateTypeEnum.EXPORT;
import static cn.iocoder.yudao.framework.common.pojo.CommonResult.success;

@Tag(name = "管理后台 - 班次")
@RestController
@RequestMapping("/mdm/shift")
@Validated
public class ShiftController {

    @Resource
    private ShiftService shiftService;

    @PostMapping("/create")
    @Operation(summary = "创建班次")
    @PreAuthorize("@ss.hasPermission('mdm:shift:create')")
    public CommonResult<Long> createShift(@Valid @RequestBody ShiftSaveReqVO createReqVO) {
        return success(shiftService.createShift(createReqVO));
    }

    @PutMapping("/update")
    @Operation(summary = "修改班次")
    @PreAuthorize("@ss.hasPermission('mdm:shift:update')")
    public CommonResult<Boolean> updateShift(@Valid @RequestBody ShiftSaveReqVO updateReqVO) {
        shiftService.updateShift(updateReqVO);
        return success(true);
    }

    @DeleteMapping("/delete")
    @Operation(summary = "删除班次")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:shift:delete')")
    public CommonResult<Boolean> deleteShift(@RequestParam("id") Long id) {
        shiftService.deleteShift(id);
        return success(true);
    }

    @DeleteMapping("/delete-list")
    @Operation(summary = "批量删除班次")
    @Parameter(name = "ids", description = "编号列表", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:shift:delete')")
    public CommonResult<Boolean> deleteShiftList(@RequestParam("ids") List<Long> ids) {
        shiftService.deleteShiftList(ids);
        return success(true);
    }

    @GetMapping("/get")
    @Operation(summary = "获得班次详情")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:shift:query')")
    public CommonResult<ShiftRespVO> getShift(@RequestParam("id") Long id) {
        ShiftDO shift = shiftService.getShift(id);
        return success(ShiftConvert.INSTANCE.convert(shift));
    }

    @GetMapping("/page")
    @Operation(summary = "获得班次分页")
    @PreAuthorize("@ss.hasPermission('mdm:shift:query')")
    public CommonResult<PageResult<ShiftRespVO>> getShiftPage(@Valid ShiftPageReqVO pageReqVO) {
        PageResult<ShiftDO> pageResult = shiftService.getShiftPage(pageReqVO);
        return success(ShiftConvert.INSTANCE.convertPage(pageResult));
    }

    @GetMapping("/simple-list")
    @Operation(summary = "获得班次精简列表")
    @PreAuthorize("@ss.hasPermission('mdm:shift:query')")
    public CommonResult<List<ShiftSimpleRespVO>> getShiftSimpleList() {
        List<ShiftDO> list = shiftService.getShiftSimpleList();
        return success(ShiftConvert.INSTANCE.convertSimpleList(list));
    }

    @GetMapping("/export-excel")
    @Operation(summary = "导出班次 Excel")
    @PreAuthorize("@ss.hasPermission('mdm:shift:export')")
    @ApiAccessLog(operateType = EXPORT)
    public void exportExcel(@Validated ShiftPageReqVO reqVO, HttpServletResponse response) throws IOException {
        reqVO.setPageSize(PageParam.PAGE_SIZE_NONE);
        List<ShiftDO> list = shiftService.getShiftPage(reqVO).getList();
        ExcelUtils.write(response, "班次数据.xls", "数据", ShiftRespVO.class,
                BeanUtils.toBean(list, ShiftRespVO.class));
    }

    @GetMapping("/get-import-template")
    @Operation(summary = "获得导入模板")
    public void getImportTemplate(HttpServletResponse response) throws IOException {
        List<ShiftImportExcelVO> list = Arrays.asList(
                ShiftImportExcelVO.builder().shiftCode("S001").shiftName("早班").jtglName("早班")
                        .startTime("06:00:00").endTime("14:00:00").businessDate(LocalDate.now()).build()
        );
        ExcelUtils.write(response, "班次导入模板.xls", "数据", ShiftImportExcelVO.class, list);
    }

    @PostMapping("/import")
    @Operation(summary = "导入班次")
    @Parameter(name = "file", description = "Excel 文件", required = true)
    @Parameter(name = "updateSupport", description = "是否支持更新，默认为 false", example = "true")
    @PreAuthorize("@ss.hasPermission('mdm:shift:import')")
    public CommonResult<ShiftImportRespVO> importExcel(@RequestParam("file") MultipartFile file,
                                                        @RequestParam(value = "updateSupport", required = false, defaultValue = "false") Boolean updateSupport) throws Exception {
        List<ShiftImportExcelVO> list = ExcelUtils.read(file, ShiftImportExcelVO.class);
        return success(shiftService.importShiftList(list, updateSupport));
    }

}
