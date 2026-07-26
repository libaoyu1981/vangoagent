package cn.iocoder.yudao.module.mdm.controller.admin.stationtagcategory;

import cn.iocoder.yudao.framework.apilog.core.annotation.ApiAccessLog;
import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.framework.excel.core.util.ExcelUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagcategory.vo.*;
import cn.iocoder.yudao.module.mdm.convert.stationtag.StationTagCategoryConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag.StationTagCategoryDO;
import cn.iocoder.yudao.module.mdm.service.stationtag.StationTagCategoryService;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.tags.Tag;
import jakarta.annotation.Resource;
import jakarta.servlet.http.HttpServletResponse;
import jakarta.validation.Valid;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.*;

import java.io.IOException;
import java.util.List;

import static cn.iocoder.yudao.framework.apilog.core.enums.OperateTypeEnum.EXPORT;
import static cn.iocoder.yudao.framework.common.pojo.CommonResult.success;

@Tag(name = "管理后台 - 油站标签分类")
@RestController
@RequestMapping("/mdm/station-tag-category")
@Validated
public class StationTagCategoryController {

    @Resource
    private StationTagCategoryService stationTagCategoryService;

    @PostMapping("/create")
    @Operation(summary = "创建标签分类")
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-category:create')")
    public CommonResult<Long> createCategory(@Valid @RequestBody StationTagCategorySaveReqVO createReqVO) {
        return success(stationTagCategoryService.createCategory(createReqVO));
    }

    @PutMapping("/update")
    @Operation(summary = "修改标签分类")
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-category:update')")
    public CommonResult<Boolean> updateCategory(@Valid @RequestBody StationTagCategorySaveReqVO updateReqVO) {
        stationTagCategoryService.updateCategory(updateReqVO);
        return success(true);
    }

    @DeleteMapping("/delete")
    @Operation(summary = "删除标签分类")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-category:delete')")
    public CommonResult<Boolean> deleteCategory(@RequestParam("id") Long id) {
        stationTagCategoryService.deleteCategory(id);
        return success(true);
    }

    @GetMapping("/get")
    @Operation(summary = "获得标签分类详情")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-category:query')")
    public CommonResult<StationTagCategoryRespVO> getCategory(@RequestParam("id") Long id) {
        StationTagCategoryDO category = stationTagCategoryService.getCategory(id);
        return success(StationTagCategoryConvert.INSTANCE.convert(category));
    }

    @GetMapping("/list")
    @Operation(summary = "获得标签分类列表")
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-category:query')")
    public CommonResult<List<StationTagCategoryRespVO>> getCategoryList(@Valid StationTagCategoryListReqVO reqVO) {
        List<StationTagCategoryDO> list = stationTagCategoryService.getCategoryList(reqVO);
        return success(StationTagCategoryConvert.INSTANCE.convertList(list));
    }

    @GetMapping("/simple-list")
    @Operation(summary = "获得标签分类精简列表")
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-category:query')")
    public CommonResult<List<StationTagCategorySimpleRespVO>> getCategorySimpleList() {
        List<StationTagCategoryDO> list = stationTagCategoryService.getCategorySimpleList();
        return success(StationTagCategoryConvert.INSTANCE.convertSimpleList(list));
    }

    @GetMapping("/export-excel")
    @Operation(summary = "导出标签分类 Excel")
    @PreAuthorize("@ss.hasPermission('mdm:station-tag-category:export')")
    @ApiAccessLog(operateType = EXPORT)
    public void exportExcel(@Validated StationTagCategoryListReqVO reqVO, HttpServletResponse response) throws IOException {
        List<StationTagCategoryDO> list = stationTagCategoryService.getCategoryList(reqVO);
        ExcelUtils.write(response, "标签分类数据.xls", "数据", StationTagCategoryRespVO.class,
                BeanUtils.toBean(list, StationTagCategoryRespVO.class));
    }

}
