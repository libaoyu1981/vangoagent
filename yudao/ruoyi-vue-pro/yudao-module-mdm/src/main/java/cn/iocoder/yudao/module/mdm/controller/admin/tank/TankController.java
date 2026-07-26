package cn.iocoder.yudao.module.mdm.controller.admin.tank;

import cn.iocoder.yudao.framework.apilog.core.annotation.ApiAccessLog;
import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.framework.common.pojo.PageParam;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.framework.excel.core.util.ExcelUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.tank.vo.*;
import cn.iocoder.yudao.module.mdm.convert.tank.TankConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.tank.TankDO;
import cn.iocoder.yudao.module.mdm.service.tank.TankService;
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

@Tag(name = "管理后台 - 油罐")
@RestController
@RequestMapping("/mdm/tank")
@Validated
public class TankController {

    @Resource
    private TankService tankService;

    @PostMapping("/create")
    @Operation(summary = "创建油罐")
    @PreAuthorize("@ss.hasPermission('mdm:tank:create')")
    public CommonResult<Long> createTank(@Valid @RequestBody TankSaveReqVO createReqVO) {
        return success(tankService.createTank(createReqVO));
    }

    @PutMapping("/update")
    @Operation(summary = "修改油罐")
    @PreAuthorize("@ss.hasPermission('mdm:tank:update')")
    public CommonResult<Boolean> updateTank(@Valid @RequestBody TankSaveReqVO updateReqVO) {
        tankService.updateTank(updateReqVO);
        return success(true);
    }

    @DeleteMapping("/delete")
    @Operation(summary = "删除油罐")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:tank:delete')")
    public CommonResult<Boolean> deleteTank(@RequestParam("id") Long id) {
        tankService.deleteTank(id);
        return success(true);
    }

    @DeleteMapping("/delete-list")
    @Operation(summary = "批量删除油罐")
    @Parameter(name = "ids", description = "编号列表", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:tank:delete')")
    public CommonResult<Boolean> deleteTankList(@RequestParam("ids") List<Long> ids) {
        tankService.deleteTankList(ids);
        return success(true);
    }

    @GetMapping("/get")
    @Operation(summary = "获得油罐详情")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:tank:query')")
    public CommonResult<TankRespVO> getTank(@RequestParam("id") Long id) {
        TankDO tank = tankService.getTank(id);
        return success(TankConvert.INSTANCE.convert(tank));
    }

    @GetMapping("/page")
    @Operation(summary = "获得油罐分页")
    @PreAuthorize("@ss.hasPermission('mdm:tank:query')")
    public CommonResult<PageResult<TankRespVO>> getTankPage(@Valid TankPageReqVO pageReqVO) {
        PageResult<TankDO> pageResult = tankService.getTankPage(pageReqVO);
        return success(TankConvert.INSTANCE.convertPage(pageResult));
    }

    @GetMapping("/simple-list")
    @Operation(summary = "获得油罐精简列表")
    @PreAuthorize("@ss.hasPermission('mdm:tank:query')")
    public CommonResult<List<TankSimpleRespVO>> getTankSimpleList() {
        List<TankDO> list = tankService.getTankSimpleList();
        return success(TankConvert.INSTANCE.convertSimpleList(list));
    }

    @GetMapping("/export-excel")
    @Operation(summary = "导出油罐 Excel")
    @PreAuthorize("@ss.hasPermission('mdm:tank:export')")
    @ApiAccessLog(operateType = EXPORT)
    public void exportExcel(@Validated TankPageReqVO reqVO, HttpServletResponse response) throws IOException {
        reqVO.setPageSize(PageParam.PAGE_SIZE_NONE);
        List<TankDO> list = tankService.getTankPage(reqVO).getList();
        ExcelUtils.write(response, "油罐数据.xls", "数据", TankRespVO.class,
                BeanUtils.toBean(list, TankRespVO.class));
    }

    @GetMapping("/get-import-template")
    @Operation(summary = "获得导入模板")
    public void getImportTemplate(HttpServletResponse response) throws IOException {
        List<TankImportExcelVO> list = Arrays.asList(
                TankImportExcelVO.builder().tankCode("T001").tankName("1号油罐").stationCode("00000001")
                        .oilCode("92#").capacity(50000).safetyLowerLimit(5000).status(1).build()
        );
        ExcelUtils.write(response, "油罐导入模板.xls", "数据", TankImportExcelVO.class, list);
    }

    @PostMapping("/import")
    @Operation(summary = "导入油罐")
    @Parameter(name = "file", description = "Excel 文件", required = true)
    @Parameter(name = "updateSupport", description = "是否支持更新，默认为 false", example = "true")
    @PreAuthorize("@ss.hasPermission('mdm:tank:import')")
    public CommonResult<TankImportRespVO> importExcel(@RequestParam("file") MultipartFile file,
                                                       @RequestParam(value = "updateSupport", required = false, defaultValue = "false") Boolean updateSupport) throws Exception {
        List<TankImportExcelVO> list = ExcelUtils.read(file, TankImportExcelVO.class);
        return success(tankService.importTankList(list, updateSupport));
    }

}
