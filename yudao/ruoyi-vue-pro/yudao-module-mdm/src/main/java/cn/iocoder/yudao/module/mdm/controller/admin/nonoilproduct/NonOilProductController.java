package cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct;

import cn.iocoder.yudao.framework.apilog.core.annotation.ApiAccessLog;
import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.framework.common.pojo.PageParam;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.framework.excel.core.util.ExcelUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.nonoilproduct.vo.*;
import cn.iocoder.yudao.module.mdm.convert.nonoilproduct.NonOilProductConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.nonoilproduct.NonOilProductDO;
import cn.iocoder.yudao.module.mdm.service.nonoilproduct.NonOilProductService;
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
import java.math.BigDecimal;
import java.util.Arrays;
import java.util.List;

import static cn.iocoder.yudao.framework.apilog.core.enums.OperateTypeEnum.EXPORT;
import static cn.iocoder.yudao.framework.common.pojo.CommonResult.success;

@Tag(name = "管理后台 - 非油品")
@RestController
@RequestMapping("/mdm/non-oil-product")
@Validated
public class NonOilProductController {

    @Resource
    private NonOilProductService nonOilProductService;

    @PostMapping("/create")
    @Operation(summary = "创建非油品")
    @PreAuthorize("@ss.hasPermission('mdm:non-oil-product:create')")
    public CommonResult<Long> createNonOilProduct(@Valid @RequestBody NonOilProductSaveReqVO createReqVO) {
        return success(nonOilProductService.createNonOilProduct(createReqVO));
    }

    @PutMapping("/update")
    @Operation(summary = "修改非油品")
    @PreAuthorize("@ss.hasPermission('mdm:non-oil-product:update')")
    public CommonResult<Boolean> updateNonOilProduct(@Valid @RequestBody NonOilProductSaveReqVO updateReqVO) {
        nonOilProductService.updateNonOilProduct(updateReqVO);
        return success(true);
    }

    @DeleteMapping("/delete")
    @Operation(summary = "删除非油品")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:non-oil-product:delete')")
    public CommonResult<Boolean> deleteNonOilProduct(@RequestParam("id") Long id) {
        nonOilProductService.deleteNonOilProduct(id);
        return success(true);
    }

    @DeleteMapping("/delete-list")
    @Operation(summary = "批量删除非油品")
    @Parameter(name = "ids", description = "编号列表", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:non-oil-product:delete')")
    public CommonResult<Boolean> deleteNonOilProductList(@RequestParam("ids") List<Long> ids) {
        nonOilProductService.deleteNonOilProductList(ids);
        return success(true);
    }

    @GetMapping("/get")
    @Operation(summary = "获得非油品详情")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:non-oil-product:query')")
    public CommonResult<NonOilProductRespVO> getNonOilProduct(@RequestParam("id") Long id) {
        NonOilProductDO nonOilProduct = nonOilProductService.getNonOilProduct(id);
        return success(NonOilProductConvert.INSTANCE.convert(nonOilProduct));
    }

    @GetMapping("/page")
    @Operation(summary = "获得非油品分页")
    @PreAuthorize("@ss.hasPermission('mdm:non-oil-product:query')")
    public CommonResult<PageResult<NonOilProductRespVO>> getNonOilProductPage(@Valid NonOilProductPageReqVO pageReqVO) {
        PageResult<NonOilProductDO> pageResult = nonOilProductService.getNonOilProductPage(pageReqVO);
        return success(NonOilProductConvert.INSTANCE.convertPage(pageResult));
    }

    @GetMapping("/simple-list")
    @Operation(summary = "获得非油品精简列表")
    @PreAuthorize("@ss.hasPermission('mdm:non-oil-product:query')")
    public CommonResult<List<NonOilProductSimpleRespVO>> getNonOilProductSimpleList() {
        List<NonOilProductDO> list = nonOilProductService.getNonOilProductSimpleList();
        return success(NonOilProductConvert.INSTANCE.convertSimpleList(list));
    }

    @GetMapping("/export-excel")
    @Operation(summary = "导出非油品 Excel")
    @PreAuthorize("@ss.hasPermission('mdm:non-oil-product:export')")
    @ApiAccessLog(operateType = EXPORT)
    public void exportExcel(@Validated NonOilProductPageReqVO reqVO, HttpServletResponse response) throws IOException {
        reqVO.setPageSize(PageParam.PAGE_SIZE_NONE);
        List<NonOilProductDO> list = nonOilProductService.getNonOilProductPage(reqVO).getList();
        ExcelUtils.write(response, "非油品数据.xls", "数据", NonOilProductRespVO.class,
                BeanUtils.toBean(list, NonOilProductRespVO.class));
    }

    @GetMapping("/get-import-template")
    @Operation(summary = "获得导入模板")
    public void getImportTemplate(HttpServletResponse response) throws IOException {
        List<NonOilProductImportExcelVO> list = Arrays.asList(
                NonOilProductImportExcelVO.builder().barcode("6901234567890").productName("示例商品")
                        .categoryLevel1("饮料").categoryLevel2("碳酸饮料").categoryLevel3("可乐")
                        .unit("瓶").taxRate(new BigDecimal("0.13")).status(1).build()
        );
        ExcelUtils.write(response, "非油品导入模板.xls", "数据", NonOilProductImportExcelVO.class, list);
    }

    @PostMapping("/import")
    @Operation(summary = "导入非油品")
    @Parameter(name = "file", description = "Excel 文件", required = true)
    @Parameter(name = "updateSupport", description = "是否支持更新，默认为 false", example = "true")
    @PreAuthorize("@ss.hasPermission('mdm:non-oil-product:import')")
    public CommonResult<NonOilProductImportRespVO> importExcel(@RequestParam("file") MultipartFile file,
                                                                @RequestParam(value = "updateSupport", required = false, defaultValue = "false") Boolean updateSupport) throws Exception {
        List<NonOilProductImportExcelVO> list = ExcelUtils.read(file, NonOilProductImportExcelVO.class);
        return success(nonOilProductService.importNonOilProductList(list, updateSupport));
    }

}
