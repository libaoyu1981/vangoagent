package cn.iocoder.yudao.module.mdm.controller.admin.gun;

import cn.iocoder.yudao.framework.apilog.core.annotation.ApiAccessLog;
import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.framework.common.pojo.PageParam;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.framework.excel.core.util.ExcelUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.gun.vo.*;
import cn.iocoder.yudao.module.mdm.convert.gun.GunConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.gun.GunDO;
import cn.iocoder.yudao.module.mdm.service.gun.GunService;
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

@Tag(name = "管理后台 - 油枪")
@RestController
@RequestMapping("/mdm/gun")
@Validated
public class GunController {

    @Resource
    private GunService gunService;

    @PostMapping("/create")
    @Operation(summary = "创建油枪")
    @PreAuthorize("@ss.hasPermission('mdm:gun:create')")
    public CommonResult<Long> createGun(@Valid @RequestBody GunSaveReqVO createReqVO) {
        return success(gunService.createGun(createReqVO));
    }

    @PutMapping("/update")
    @Operation(summary = "修改油枪")
    @PreAuthorize("@ss.hasPermission('mdm:gun:update')")
    public CommonResult<Boolean> updateGun(@Valid @RequestBody GunSaveReqVO updateReqVO) {
        gunService.updateGun(updateReqVO);
        return success(true);
    }

    @DeleteMapping("/delete")
    @Operation(summary = "删除油枪")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:gun:delete')")
    public CommonResult<Boolean> deleteGun(@RequestParam("id") Long id) {
        gunService.deleteGun(id);
        return success(true);
    }

    @DeleteMapping("/delete-list")
    @Operation(summary = "批量删除油枪")
    @Parameter(name = "ids", description = "编号列表", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:gun:delete')")
    public CommonResult<Boolean> deleteGunList(@RequestParam("ids") List<Long> ids) {
        gunService.deleteGunList(ids);
        return success(true);
    }

    @GetMapping("/get")
    @Operation(summary = "获得油枪详情")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:gun:query')")
    public CommonResult<GunRespVO> getGun(@RequestParam("id") Long id) {
        GunDO gun = gunService.getGun(id);
        return success(GunConvert.INSTANCE.convert(gun));
    }

    @GetMapping("/page")
    @Operation(summary = "获得油枪分页")
    @PreAuthorize("@ss.hasPermission('mdm:gun:query')")
    public CommonResult<PageResult<GunRespVO>> getGunPage(@Valid GunPageReqVO pageReqVO) {
        PageResult<GunDO> pageResult = gunService.getGunPage(pageReqVO);
        return success(GunConvert.INSTANCE.convertPage(pageResult));
    }

    @GetMapping("/simple-list")
    @Operation(summary = "获得油枪精简列表")
    @PreAuthorize("@ss.hasPermission('mdm:gun:query')")
    public CommonResult<List<GunSimpleRespVO>> getGunSimpleList() {
        List<GunDO> list = gunService.getGunSimpleList();
        return success(GunConvert.INSTANCE.convertSimpleList(list));
    }

    @GetMapping("/export-excel")
    @Operation(summary = "导出油枪 Excel")
    @PreAuthorize("@ss.hasPermission('mdm:gun:export')")
    @ApiAccessLog(operateType = EXPORT)
    public void exportExcel(@Validated GunPageReqVO reqVO, HttpServletResponse response) throws IOException {
        reqVO.setPageSize(PageParam.PAGE_SIZE_NONE);
        List<GunDO> list = gunService.getGunPage(reqVO).getList();
        ExcelUtils.write(response, "油枪数据.xls", "数据", GunRespVO.class,
                BeanUtils.toBean(list, GunRespVO.class));
    }

    @GetMapping("/get-import-template")
    @Operation(summary = "获得导入模板")
    public void getImportTemplate(HttpServletResponse response) throws IOException {
        List<GunImportExcelVO> list = Arrays.asList(
                GunImportExcelVO.builder().gunCode("G001").gunSeq("01").stationCode("00000001")
                        .tankCode("T001").oilCode("92#").jtglName("1号枪").status(1).build()
        );
        ExcelUtils.write(response, "油枪导入模板.xls", "数据", GunImportExcelVO.class, list);
    }

    @PostMapping("/import")
    @Operation(summary = "导入油枪")
    @Parameter(name = "file", description = "Excel 文件", required = true)
    @Parameter(name = "updateSupport", description = "是否支持更新，默认为 false", example = "true")
    @PreAuthorize("@ss.hasPermission('mdm:gun:import')")
    public CommonResult<GunImportRespVO> importExcel(@RequestParam("file") MultipartFile file,
                                                      @RequestParam(value = "updateSupport", required = false, defaultValue = "false") Boolean updateSupport) throws Exception {
        List<GunImportExcelVO> list = ExcelUtils.read(file, GunImportExcelVO.class);
        return success(gunService.importGunList(list, updateSupport));
    }

}
