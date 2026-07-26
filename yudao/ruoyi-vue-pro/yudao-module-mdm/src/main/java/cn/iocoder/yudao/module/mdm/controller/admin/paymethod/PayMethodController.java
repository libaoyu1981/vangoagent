package cn.iocoder.yudao.module.mdm.controller.admin.paymethod;

import cn.iocoder.yudao.framework.apilog.core.annotation.ApiAccessLog;
import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.framework.common.pojo.PageParam;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.framework.excel.core.util.ExcelUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo.*;
import cn.iocoder.yudao.module.mdm.convert.paymethod.PayMethodConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.paymethod.PayMethodDO;
import cn.iocoder.yudao.module.mdm.service.paymethod.PayMethodService;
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

@Tag(name = "管理后台 - 支付方式")
@RestController
@RequestMapping("/mdm/payment-method")
@Validated
public class PayMethodController {

    @Resource
    private PayMethodService payMethodService;

    @PostMapping("/create")
    @Operation(summary = "创建支付方式")
    @PreAuthorize("@ss.hasPermission('mdm:payment-method:create')")
    public CommonResult<Long> createPayMethod(@Valid @RequestBody PayMethodSaveReqVO createReqVO) {
        return success(payMethodService.createPayMethod(createReqVO));
    }

    @PutMapping("/update")
    @Operation(summary = "修改支付方式")
    @PreAuthorize("@ss.hasPermission('mdm:payment-method:update')")
    public CommonResult<Boolean> updatePayMethod(@Valid @RequestBody PayMethodSaveReqVO updateReqVO) {
        payMethodService.updatePayMethod(updateReqVO);
        return success(true);
    }

    @DeleteMapping("/delete")
    @Operation(summary = "删除支付方式")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:payment-method:delete')")
    public CommonResult<Boolean> deletePayMethod(@RequestParam("id") Long id) {
        payMethodService.deletePayMethod(id);
        return success(true);
    }

    @DeleteMapping("/delete-list")
    @Operation(summary = "批量删除支付方式")
    @Parameter(name = "ids", description = "编号列表", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:payment-method:delete')")
    public CommonResult<Boolean> deletePayMethodList(@RequestParam("ids") List<Long> ids) {
        payMethodService.deletePayMethodList(ids);
        return success(true);
    }

    @GetMapping("/get")
    @Operation(summary = "获得支付方式详情")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:payment-method:query')")
    public CommonResult<PayMethodRespVO> getPayMethod(@RequestParam("id") Long id) {
        return success(PayMethodConvert.INSTANCE.convert(payMethodService.getPayMethod(id)));
    }

    @GetMapping("/page")
    @Operation(summary = "获得支付方式分页")
    @PreAuthorize("@ss.hasPermission('mdm:payment-method:query')")
    public CommonResult<PageResult<PayMethodRespVO>> getPayMethodPage(@Valid PayMethodPageReqVO pageReqVO) {
        return success(PayMethodConvert.INSTANCE.convertPage(payMethodService.getPayMethodPage(pageReqVO)));
    }

    @GetMapping("/simple-list")
    @Operation(summary = "获得支付方式精简列表")
    @PreAuthorize("@ss.hasPermission('mdm:payment-method:query')")
    public CommonResult<List<PayMethodSimpleRespVO>> getPayMethodSimpleList() {
        List<PayMethodDO> list = payMethodService.getPayMethodSimpleList();
        return success(PayMethodConvert.INSTANCE.convertSimpleList(list));
    }

    @GetMapping("/export-excel")
    @Operation(summary = "导出支付方式 Excel")
    @PreAuthorize("@ss.hasPermission('mdm:payment-method:export')")
    @ApiAccessLog(operateType = EXPORT)
    public void exportExcel(@Validated PayMethodPageReqVO reqVO, HttpServletResponse response) throws IOException {
        reqVO.setPageSize(PageParam.PAGE_SIZE_NONE);
        List<PayMethodDO> list = payMethodService.getPayMethodPage(reqVO).getList();
        ExcelUtils.write(response, "支付方式数据.xls", "数据", PayMethodRespVO.class,
                BeanUtils.toBean(list, PayMethodRespVO.class));
    }

    @GetMapping("/get-import-template")
    @Operation(summary = "获得导入模板")
    public void getImportTemplate(HttpServletResponse response) throws IOException {
        List<PayMethodImportExcelVO> list = Arrays.asList(
                PayMethodImportExcelVO.builder().payCode("WX").payName("微信支付").categoryLevel1("电子支付")
                        .reconcileCode("WX001").jtglOilName("微信油品").jtglNonOilName("微信非油品").status(1).build()
        );
        ExcelUtils.write(response, "支付方式导入模板.xls", "数据", PayMethodImportExcelVO.class, list);
    }

    @PostMapping("/import")
    @Operation(summary = "导入支付方式")
    @Parameter(name = "file", description = "Excel 文件", required = true)
    @Parameter(name = "updateSupport", description = "是否支持更新，默认为 false", example = "true")
    @PreAuthorize("@ss.hasPermission('mdm:payment-method:import')")
    public CommonResult<PayMethodImportRespVO> importExcel(@RequestParam("file") MultipartFile file,
                                                            @RequestParam(value = "updateSupport", required = false, defaultValue = "false") Boolean updateSupport) throws Exception {
        List<PayMethodImportExcelVO> list = ExcelUtils.read(file, PayMethodImportExcelVO.class);
        return success(payMethodService.importPayMethodList(list, updateSupport));
    }

}
