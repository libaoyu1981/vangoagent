package cn.iocoder.yudao.module.mdm.controller.admin.oilproduct;

import cn.iocoder.yudao.framework.apilog.core.annotation.ApiAccessLog;
import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.framework.common.pojo.PageParam;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.framework.excel.core.util.ExcelUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo.*;
import cn.iocoder.yudao.module.mdm.convert.oilproduct.OilProductConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.oilproduct.OilProductDO;
import cn.iocoder.yudao.module.mdm.service.oilproduct.OilProductService;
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

@Tag(name = "管理后台 - 油品")
@RestController
@RequestMapping("/mdm/oil-product")
@Validated
public class OilProductController {

    @Resource
    private OilProductService oilProductService;

    @PostMapping("/create")
    @Operation(summary = "创建油品")
    @PreAuthorize("@ss.hasPermission('mdm:oil-product:create')")
    public CommonResult<Long> createOilProduct(@Valid @RequestBody OilProductSaveReqVO createReqVO) {
        return success(oilProductService.createOilProduct(createReqVO));
    }

    @PutMapping("/update")
    @Operation(summary = "修改油品")
    @PreAuthorize("@ss.hasPermission('mdm:oil-product:update')")
    public CommonResult<Boolean> updateOilProduct(@Valid @RequestBody OilProductSaveReqVO updateReqVO) {
        oilProductService.updateOilProduct(updateReqVO);
        return success(true);
    }

    @DeleteMapping("/delete")
    @Operation(summary = "删除油品")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:oil-product:delete')")
    public CommonResult<Boolean> deleteOilProduct(@RequestParam("id") Long id) {
        oilProductService.deleteOilProduct(id);
        return success(true);
    }

    @DeleteMapping("/delete-list")
    @Operation(summary = "批量删除油品")
    @Parameter(name = "ids", description = "编号列表", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:oil-product:delete')")
    public CommonResult<Boolean> deleteOilProductList(@RequestParam("ids") List<Long> ids) {
        oilProductService.deleteOilProductList(ids);
        return success(true);
    }

    @GetMapping("/get")
    @Operation(summary = "获得油品详情")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:oil-product:query')")
    public CommonResult<OilProductRespVO> getOilProduct(@RequestParam("id") Long id) {
        OilProductDO oilProduct = oilProductService.getOilProduct(id);
        return success(OilProductConvert.INSTANCE.convert(oilProduct));
    }

    @GetMapping("/page")
    @Operation(summary = "获得油品分页")
    @PreAuthorize("@ss.hasPermission('mdm:oil-product:query')")
    public CommonResult<PageResult<OilProductRespVO>> getOilProductPage(@Valid OilProductPageReqVO pageReqVO) {
        PageResult<OilProductDO> pageResult = oilProductService.getOilProductPage(pageReqVO);
        return success(OilProductConvert.INSTANCE.convertPage(pageResult));
    }

    @GetMapping("/simple-list")
    @Operation(summary = "获得油品精简列表")
    @PreAuthorize("@ss.hasPermission('mdm:oil-product:query')")
    public CommonResult<List<OilProductSimpleRespVO>> getOilProductSimpleList() {
        List<OilProductDO> list = oilProductService.getOilProductSimpleList();
        return success(OilProductConvert.INSTANCE.convertSimpleList(list));
    }

    @GetMapping("/export-excel")
    @Operation(summary = "导出油品 Excel")
    @PreAuthorize("@ss.hasPermission('mdm:oil-product:export')")
    @ApiAccessLog(operateType = EXPORT)
    public void exportExcel(@Validated OilProductPageReqVO reqVO, HttpServletResponse response) throws IOException {
        reqVO.setPageSize(PageParam.PAGE_SIZE_NONE);
        List<OilProductDO> list = oilProductService.getOilProductPage(reqVO).getList();
        ExcelUtils.write(response, "油品数据.xls", "数据", OilProductRespVO.class,
                BeanUtils.toBean(list, OilProductRespVO.class));
    }

    @GetMapping("/get-import-template")
    @Operation(summary = "获得导入模板")
    public void getImportTemplate(HttpServletResponse response) throws IOException {
        List<OilProductImportExcelVO> list = Arrays.asList(
                OilProductImportExcelVO.builder().oilCode("92#").standardName("92号汽油").category("汽油")
                        .jtglName("92#汽油").sapName("92#").emissionStandard("国VI").status(1).build()
        );
        ExcelUtils.write(response, "油品导入模板.xls", "数据", OilProductImportExcelVO.class, list);
    }

    @PostMapping("/import")
    @Operation(summary = "导入油品")
    @Parameter(name = "file", description = "Excel 文件", required = true)
    @Parameter(name = "updateSupport", description = "是否支持更新，默认为 false", example = "true")
    @PreAuthorize("@ss.hasPermission('mdm:oil-product:import')")
    public CommonResult<OilProductImportRespVO> importExcel(@RequestParam("file") MultipartFile file,
                                                             @RequestParam(value = "updateSupport", required = false, defaultValue = "false") Boolean updateSupport) throws Exception {
        List<OilProductImportExcelVO> list = ExcelUtils.read(file, OilProductImportExcelVO.class);
        return success(oilProductService.importOilProductList(list, updateSupport));
    }

}
