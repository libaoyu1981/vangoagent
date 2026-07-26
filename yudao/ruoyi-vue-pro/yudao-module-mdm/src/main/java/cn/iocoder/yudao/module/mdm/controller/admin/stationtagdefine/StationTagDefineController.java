package cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine;

import cn.iocoder.yudao.framework.apilog.core.annotation.ApiAccessLog;
import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.framework.common.pojo.PageParam;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.framework.excel.core.util.ExcelUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo.*;
import cn.iocoder.yudao.module.mdm.convert.stationtag.StationTagDefineConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag.StationTagDefineDO;
import cn.iocoder.yudao.module.mdm.service.stationtag.StationTagDefineService;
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

@Tag(name = "管理后台 - 油站标签定义")
@RestController
@RequestMapping("/mdm/station-tag-define")
@Validated
public class StationTagDefineController {

    @Resource
    private StationTagDefineService stationTagDefineService;

    @PostMapping("/create")
    @Operation(summary = "创建标签定义")
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-define:create')")
    public CommonResult<Long> createDefine(@Valid @RequestBody StationTagDefineSaveReqVO createReqVO) {
        return success(stationTagDefineService.createDefine(createReqVO));
    }

    @PutMapping("/update")
    @Operation(summary = "修改标签定义")
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-define:update')")
    public CommonResult<Boolean> updateDefine(@Valid @RequestBody StationTagDefineSaveReqVO updateReqVO) {
        stationTagDefineService.updateDefine(updateReqVO);
        return success(true);
    }

    @DeleteMapping("/delete")
    @Operation(summary = "删除标签定义")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-define:delete')")
    public CommonResult<Boolean> deleteDefine(@RequestParam("id") Long id) {
        stationTagDefineService.deleteDefine(id);
        return success(true);
    }

    @DeleteMapping("/delete-list")
    @Operation(summary = "批量删除标签定义")
    @Parameter(name = "ids", description = "编号列表", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-define:delete')")
    public CommonResult<Boolean> deleteDefineList(@RequestParam("ids") List<Long> ids) {
        stationTagDefineService.deleteDefineList(ids);
        return success(true);
    }

    @GetMapping("/get")
    @Operation(summary = "获得标签定义详情")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-define:query')")
    public CommonResult<StationTagDefineRespVO> getDefine(@RequestParam("id") Long id) {
        StationTagDefineDO define = stationTagDefineService.getDefine(id);
        return success(StationTagDefineConvert.INSTANCE.convert(define));
    }

    @GetMapping("/page")
    @Operation(summary = "获得标签定义分页")
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-define:query')")
    public CommonResult<PageResult<StationTagDefineRespVO>> getDefinePage(@Valid StationTagDefinePageReqVO pageReqVO) {
        PageResult<StationTagDefineDO> pageResult = stationTagDefineService.getDefinePage(pageReqVO);
        return success(StationTagDefineConvert.INSTANCE.convertPage(pageResult));
    }

    @GetMapping("/simple-list")
    @Operation(summary = "获得标签定义精简列表")
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-define:query')")
    public CommonResult<List<StationTagDefineSimpleRespVO>> getDefineSimpleList() {
        List<StationTagDefineDO> list = stationTagDefineService.getDefineSimpleList();
        return success(StationTagDefineConvert.INSTANCE.convertSimpleList(list));
    }

    @GetMapping("/export-excel")
    @Operation(summary = "导出标签定义 Excel")
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-define:export')")
    @ApiAccessLog(operateType = EXPORT)
    public void exportExcel(@Validated StationTagDefinePageReqVO reqVO, HttpServletResponse response) throws IOException {
        reqVO.setPageSize(PageParam.PAGE_SIZE_NONE);
        List<StationTagDefineDO> list = stationTagDefineService.getDefinePage(reqVO).getList();
        ExcelUtils.write(response, "标签定义数据.xls", "数据", StationTagDefineRespVO.class,
                BeanUtils.toBean(list, StationTagDefineRespVO.class));
    }

    @GetMapping("/get-import-template")
    @Operation(summary = "获得导入模板")
    public void getImportTemplate(HttpServletResponse response) throws IOException {
        List<StationTagDefineImportExcelVO> list = Arrays.asList(
                StationTagDefineImportExcelVO.builder().categoryId(1L).tagKey("OPEN_TIME").tagName("营业时间")
                        .dataType("string").unit("小时").description("油站营业时间").sort(1).status(1).build()
        );
        ExcelUtils.write(response, "标签定义导入模板.xls", "数据", StationTagDefineImportExcelVO.class, list);
    }

    @PostMapping("/import")
    @Operation(summary = "导入标签定义")
    @Parameter(name = "file", description = "Excel 文件", required = true)
    @Parameter(name = "updateSupport", description = "是否支持更新，默认为 false", example = "true")
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-define:import')")
    public CommonResult<StationTagDefineImportRespVO> importExcel(@RequestParam("file") MultipartFile file,
                                                                   @RequestParam(value = "updateSupport", required = false, defaultValue = "false") Boolean updateSupport) throws Exception {
        List<StationTagDefineImportExcelVO> list = ExcelUtils.read(file, StationTagDefineImportExcelVO.class);
        return success(stationTagDefineService.importDefineList(list, updateSupport));
    }

}
