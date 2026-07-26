package cn.iocoder.yudao.module.mdm.controller.admin.station;

import cn.iocoder.yudao.framework.apilog.core.annotation.ApiAccessLog;
import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.framework.common.pojo.PageParam;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.framework.excel.core.util.ExcelUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.station.vo.*;
import cn.iocoder.yudao.module.mdm.convert.station.StationConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.station.StationDO;
import cn.iocoder.yudao.module.mdm.service.station.StationService;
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
import java.util.Arrays;
import java.util.List;

import static cn.iocoder.yudao.framework.apilog.core.enums.OperateTypeEnum.EXPORT;
import static cn.iocoder.yudao.framework.common.pojo.CommonResult.success;

@Tag(name = "管理后台 - 加油站")
@RestController
@RequestMapping("/mdm/station")
@Validated
public class StationController {

    @Resource
    private StationService stationService;

    @PostMapping("/create")
    @Operation(summary = "创建加油站")
    @PreAuthorize("@ss.hasPermission('mdm:station:create')")
    public CommonResult<Long> createStation(@Valid @RequestBody StationSaveReqVO createReqVO) {
        return success(stationService.createStation(createReqVO));
    }

    @PutMapping("/update")
    @Operation(summary = "修改加油站")
    @PreAuthorize("@ss.hasPermission('mdm:station:update')")
    public CommonResult<Boolean> updateStation(@Valid @RequestBody StationSaveReqVO updateReqVO) {
        stationService.updateStation(updateReqVO);
        return success(true);
    }

    @DeleteMapping("/delete")
    @Operation(summary = "删除加油站")
    @Parameter(name = "id", description = "编号", required = true, example = "1024")
    @PreAuthorize("@ss.hasPermission('mdm:station:delete')")
    public CommonResult<Boolean> deleteStation(@RequestParam("id") Long id) {
        stationService.deleteStation(id);
        return success(true);
    }

    @DeleteMapping("/delete-list")
    @Operation(summary = "批量删除加油站")
    @Parameter(name = "ids", description = "编号列表", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:station:delete')")
    public CommonResult<Boolean> deleteStationList(@RequestParam("ids") List<Long> ids) {
        stationService.deleteStationList(ids);
        return success(true);
    }

    @GetMapping("/get")
    @Operation(summary = "获得加油站详情")
    @Parameter(name = "id", description = "编号", required = true, example = "1024")
    @PreAuthorize("@ss.hasPermission('mdm:station:query')")
    public CommonResult<StationRespVO> getStation(@RequestParam("id") Long id) {
        StationDO station = stationService.getStation(id);
        return success(StationConvert.INSTANCE.convert(station));
    }

    @GetMapping("/page")
    @Operation(summary = "获得加油站分页")
    @PreAuthorize("@ss.hasPermission('mdm:station:query')")
    public CommonResult<PageResult<StationRespVO>> getStationPage(@Valid StationPageReqVO pageReqVO) {
        PageResult<StationDO> pageResult = stationService.getStationPage(pageReqVO);
        return success(StationConvert.INSTANCE.convertPage(pageResult));
    }

    @GetMapping("/simple-list")
    @Operation(summary = "获得加油站精简列表")
    @PreAuthorize("@ss.hasPermission('mdm:station:query')")
    public CommonResult<List<StationSimpleRespVO>> getStationSimpleList() {
        List<StationDO> list = stationService.getStationSimpleList();
        return success(StationConvert.INSTANCE.convertSimpleList(list));
    }

    @GetMapping("/export-excel")
    @Operation(summary = "导出加油站 Excel")
    @PreAuthorize("@ss.hasPermission('mdm:station:export')")
    @ApiAccessLog(operateType = EXPORT)
    public void exportExcel(@Validated StationPageReqVO reqVO, HttpServletResponse response) throws IOException {
        reqVO.setPageSize(PageParam.PAGE_SIZE_NONE);
        List<StationDO> list = stationService.getStationPage(reqVO).getList();
        ExcelUtils.write(response, "加油站数据.xls", "数据", StationRespVO.class,
                BeanUtils.toBean(list, StationRespVO.class));
    }

    @GetMapping("/get-import-template")
    @Operation(summary = "获得导入模板")
    public void getImportTemplate(HttpServletResponse response) throws IOException {
        List<StationImportExcelVO> list = Arrays.asList(
                StationImportExcelVO.builder().stationCode("00000001").fullName("示例加油站").shortName("示例")
                        .systemShortName("示例站").jtglName("示例交投").areaCode("A001").highwayName("G15")
                        .stationType(1).serviceAreaType(1).status(1).build()
        );
        ExcelUtils.write(response, "加油站导入模板.xls", "数据", StationImportExcelVO.class, list);
    }

    @PostMapping("/import")
    @Operation(summary = "导入加油站")
    @Parameter(name = "file", description = "Excel 文件", required = true)
    @Parameter(name = "updateSupport", description = "是否支持更新，默认为 false", example = "true")
    @PreAuthorize("@ss.hasPermission('mdm:station:import')")
    public CommonResult<StationImportRespVO> importExcel(@RequestParam("file") MultipartFile file,
                                                          @RequestParam(value = "updateSupport", required = false, defaultValue = "false") Boolean updateSupport) throws Exception {
        List<StationImportExcelVO> list = ExcelUtils.read(file, StationImportExcelVO.class);
        return success(stationService.importStationList(list, updateSupport));
    }

}
