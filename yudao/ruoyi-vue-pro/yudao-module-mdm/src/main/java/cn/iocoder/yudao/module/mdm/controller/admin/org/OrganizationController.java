package cn.iocoder.yudao.module.mdm.controller.admin.org;

import cn.iocoder.yudao.framework.apilog.core.annotation.ApiAccessLog;
import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.framework.excel.core.util.ExcelUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.org.vo.*;
import cn.iocoder.yudao.module.mdm.convert.org.OrganizationConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.org.OrganizationDO;
import cn.iocoder.yudao.module.mdm.service.org.OrganizationService;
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

@Tag(name = "管理后台 - 组织机构")
@RestController
@RequestMapping("/mdm/org")
@Validated
public class OrganizationController {

    @Resource
    private OrganizationService organizationService;

    @PostMapping("/create")
    @Operation(summary = "创建组织机构")
    @PreAuthorize("@ss.hasPermission('mdm:org:create')")
    public CommonResult<Long> createOrganization(@Valid @RequestBody OrganizationSaveReqVO createReqVO) {
        return success(organizationService.createOrganization(createReqVO));
    }

    @PutMapping("/update")
    @Operation(summary = "修改组织机构")
    @PreAuthorize("@ss.hasPermission('mdm:org:update')")
    public CommonResult<Boolean> updateOrganization(@Valid @RequestBody OrganizationSaveReqVO updateReqVO) {
        organizationService.updateOrganization(updateReqVO);
        return success(true);
    }

    @DeleteMapping("/delete")
    @Operation(summary = "删除组织机构")
    @Parameter(name = "id", description = "编号", required = true, example = "1024")
    @PreAuthorize("@ss.hasPermission('mdm:org:delete')")
    public CommonResult<Boolean> deleteOrganization(@RequestParam("id") Long id) {
        organizationService.deleteOrganization(id);
        return success(true);
    }

    @GetMapping("/get")
    @Operation(summary = "获得组织机构详情")
    @Parameter(name = "id", description = "编号", required = true, example = "1024")
    @PreAuthorize("@ss.hasPermission('mdm:org:query')")
    public CommonResult<OrganizationRespVO> getOrganization(@RequestParam("id") Long id) {
        OrganizationDO organization = organizationService.getOrganization(id);
        return success(OrganizationConvert.INSTANCE.convert(organization));
    }

    @GetMapping("/list")
    @Operation(summary = "获得组织机构列表（树形）")
    @PreAuthorize("@ss.hasPermission('mdm:org:query')")
    public CommonResult<List<OrganizationRespVO>> getOrganizationList(OrganizationListReqVO reqVO) {
        List<OrganizationDO> list = organizationService.getOrganizationList(reqVO);
        return success(OrganizationConvert.INSTANCE.convertList(list));
    }

    @GetMapping("/simple-list")
    @Operation(summary = "获得组织机构精简列表")
    @PreAuthorize("@ss.hasPermission('mdm:org:query')")
    public CommonResult<List<OrganizationSimpleRespVO>> getOrganizationSimpleList() {
        List<OrganizationDO> list = organizationService.getOrganizationSimpleList();
        return success(OrganizationConvert.INSTANCE.convertSimpleList(list));
    }

    @GetMapping("/export-excel")
    @Operation(summary = "导出组织机构 Excel")
    @PreAuthorize("@ss.hasPermission('mdm:org:export')")
    @ApiAccessLog(operateType = EXPORT)
    public void exportExcel(@Validated OrganizationListReqVO reqVO, HttpServletResponse response) throws IOException {
        List<OrganizationDO> list = organizationService.getOrganizationList(reqVO);
        ExcelUtils.write(response, "组织机构数据.xls", "数据", OrganizationRespVO.class,
                BeanUtils.toBean(list, OrganizationRespVO.class));
    }

}
