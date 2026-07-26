package cn.iocoder.yudao.module.mdm.controller.admin.ordermapping;

import cn.iocoder.yudao.framework.apilog.core.annotation.ApiAccessLog;
import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.framework.common.pojo.PageParam;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.framework.excel.core.util.ExcelUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.ordermapping.vo.*;
import cn.iocoder.yudao.module.mdm.convert.ordermapping.OrderMappingConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.ordermapping.OrderMappingDO;
import cn.iocoder.yudao.module.mdm.service.ordermapping.OrderMappingService;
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
import java.time.LocalDateTime;
import java.util.Arrays;
import java.util.List;

import static cn.iocoder.yudao.framework.apilog.core.enums.OperateTypeEnum.EXPORT;
import static cn.iocoder.yudao.framework.common.pojo.CommonResult.success;

@Tag(name = "管理后台 - 订单映射")
@RestController
@RequestMapping("/mdm/order-mapping")
@Validated
public class OrderMappingController {

    @Resource
    private OrderMappingService orderMappingService;

    @PostMapping("/create")
    @Operation(summary = "创建订单映射")
    @PreAuthorize("@ss.hasPermission('mdm:order-mapping:create')")
    public CommonResult<Long> createOrderMapping(@Valid @RequestBody OrderMappingSaveReqVO createReqVO) {
        return success(orderMappingService.createOrderMapping(createReqVO));
    }

    @PutMapping("/update")
    @Operation(summary = "修改订单映射")
    @PreAuthorize("@ss.hasPermission('mdm:order-mapping:update')")
    public CommonResult<Boolean> updateOrderMapping(@Valid @RequestBody OrderMappingSaveReqVO updateReqVO) {
        orderMappingService.updateOrderMapping(updateReqVO);
        return success(true);
    }

    @DeleteMapping("/delete")
    @Operation(summary = "删除订单映射")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:order-mapping:delete')")
    public CommonResult<Boolean> deleteOrderMapping(@RequestParam("id") Long id) {
        orderMappingService.deleteOrderMapping(id);
        return success(true);
    }

    @DeleteMapping("/delete-list")
    @Operation(summary = "批量删除订单映射")
    @Parameter(name = "ids", description = "编号列表", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:order-mapping:delete')")
    public CommonResult<Boolean> deleteOrderMappingList(@RequestParam("ids") List<Long> ids) {
        orderMappingService.deleteOrderMappingList(ids);
        return success(true);
    }

    @GetMapping("/get")
    @Operation(summary = "获得订单映射详情")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:order-mapping:query')")
    public CommonResult<OrderMappingRespVO> getOrderMapping(@RequestParam("id") Long id) {
        OrderMappingDO orderMapping = orderMappingService.getOrderMapping(id);
        return success(OrderMappingConvert.INSTANCE.convert(orderMapping));
    }

    @GetMapping("/page")
    @Operation(summary = "获得订单映射分页")
    @PreAuthorize("@ss.hasPermission('mdm:order-mapping:query')")
    public CommonResult<PageResult<OrderMappingRespVO>> getOrderMappingPage(@Valid OrderMappingPageReqVO pageReqVO) {
        PageResult<OrderMappingDO> pageResult = orderMappingService.getOrderMappingPage(pageReqVO);
        return success(OrderMappingConvert.INSTANCE.convertPage(pageResult));
    }

    @GetMapping("/simple-list")
    @Operation(summary = "获得订单映射精简列表")
    @PreAuthorize("@ss.hasPermission('mdm:order-mapping:query')")
    public CommonResult<List<OrderMappingSimpleRespVO>> getOrderMappingSimpleList() {
        List<OrderMappingDO> list = orderMappingService.getOrderMappingSimpleList();
        return success(OrderMappingConvert.INSTANCE.convertSimpleList(list));
    }

    @GetMapping("/export-excel")
    @Operation(summary = "导出订单映射 Excel")
    @PreAuthorize("@ss.hasPermission('mdm:order-mapping:export')")
    @ApiAccessLog(operateType = EXPORT)
    public void exportExcel(@Validated OrderMappingPageReqVO reqVO, HttpServletResponse response) throws IOException {
        reqVO.setPageSize(PageParam.PAGE_SIZE_NONE);
        List<OrderMappingDO> list = orderMappingService.getOrderMappingPage(reqVO).getList();
        ExcelUtils.write(response, "订单映射数据.xls", "数据", OrderMappingRespVO.class,
                BeanUtils.toBean(list, OrderMappingRespVO.class));
    }

    @GetMapping("/get-import-template")
    @Operation(summary = "获得导入模板")
    public void getImportTemplate(HttpServletResponse response) throws IOException {
        List<OrderMappingImportExcelVO> list = Arrays.asList(
                OrderMappingImportExcelVO.builder().unifiedOrderId("ORD001").sourceSystem("POS")
                        .originalOrderNo("POS001").orderType("油品").transactionTime(LocalDateTime.now())
                        .sinopecTxnSeq("TXN001").build()
        );
        ExcelUtils.write(response, "订单映射导入模板.xls", "数据", OrderMappingImportExcelVO.class, list);
    }

    @PostMapping("/import")
    @Operation(summary = "导入订单映射")
    @Parameter(name = "file", description = "Excel 文件", required = true)
    @Parameter(name = "updateSupport", description = "是否支持更新，默认为 false", example = "true")
    @PreAuthorize("@ss.hasPermission('mdm:order-mapping:import')")
    public CommonResult<OrderMappingImportRespVO> importExcel(@RequestParam("file") MultipartFile file,
                                                               @RequestParam(value = "updateSupport", required = false, defaultValue = "false") Boolean updateSupport) throws Exception {
        List<OrderMappingImportExcelVO> list = ExcelUtils.read(file, OrderMappingImportExcelVO.class);
        return success(orderMappingService.importOrderMappingList(list, updateSupport));
    }

}
