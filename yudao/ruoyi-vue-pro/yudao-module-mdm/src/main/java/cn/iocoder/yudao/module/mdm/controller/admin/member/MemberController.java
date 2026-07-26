package cn.iocoder.yudao.module.mdm.controller.admin.member;

import cn.iocoder.yudao.framework.apilog.core.annotation.ApiAccessLog;
import cn.iocoder.yudao.framework.common.pojo.CommonResult;
import cn.iocoder.yudao.framework.common.pojo.PageParam;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.framework.excel.core.util.ExcelUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.member.vo.*;
import cn.iocoder.yudao.module.mdm.convert.member.MemberConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.member.MemberDO;
import cn.iocoder.yudao.module.mdm.service.member.MemberService;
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

@Tag(name = "管理后台 - 会员")
@RestController
@RequestMapping("/mdm/member")
@Validated
public class MemberController {

    @Resource(name = "mdmMemberServiceImpl")
    private MemberService memberService;

    @PostMapping("/create")
    @Operation(summary = "创建会员")
    @PreAuthorize("@ss.hasPermission('mdm:member:create')")
    public CommonResult<Long> createMember(@Valid @RequestBody MemberSaveReqVO createReqVO) {
        return success(memberService.createMember(createReqVO));
    }

    @PutMapping("/update")
    @Operation(summary = "修改会员")
    @PreAuthorize("@ss.hasPermission('mdm:member:update')")
    public CommonResult<Boolean> updateMember(@Valid @RequestBody MemberSaveReqVO updateReqVO) {
        memberService.updateMember(updateReqVO);
        return success(true);
    }

    @DeleteMapping("/delete")
    @Operation(summary = "删除会员")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:member:delete')")
    public CommonResult<Boolean> deleteMember(@RequestParam("id") Long id) {
        memberService.deleteMember(id);
        return success(true);
    }

    @DeleteMapping("/delete-list")
    @Operation(summary = "批量删除会员")
    @Parameter(name = "ids", description = "编号列表", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:member:delete')")
    public CommonResult<Boolean> deleteMemberList(@RequestParam("ids") List<Long> ids) {
        memberService.deleteMemberList(ids);
        return success(true);
    }

    @GetMapping("/get")
    @Operation(summary = "获得会员详情")
    @Parameter(name = "id", description = "编号", required = true)
    @PreAuthorize("@ss.hasPermission('mdm:member:query')")
    public CommonResult<MemberRespVO> getMember(@RequestParam("id") Long id) {
        return success(MemberConvert.INSTANCE.convert(memberService.getMember(id)));
    }

    @GetMapping("/page")
    @Operation(summary = "获得会员分页")
    @PreAuthorize("@ss.hasPermission('mdm:member:query')")
    public CommonResult<PageResult<MemberRespVO>> getMemberPage(@Valid MemberPageReqVO pageReqVO) {
        return success(MemberConvert.INSTANCE.convertPage(memberService.getMemberPage(pageReqVO)));
    }

    @GetMapping("/simple-list")
    @Operation(summary = "获得会员精简列表")
    @PreAuthorize("@ss.hasPermission('mdm:member:query')")
    public CommonResult<List<MemberSimpleRespVO>> getMemberSimpleList() {
        return success(MemberConvert.INSTANCE.convertSimpleList(memberService.getMemberSimpleList()));
    }

    @GetMapping("/export-excel")
    @Operation(summary = "导出会员 Excel")
    @PreAuthorize("@ss.hasPermission('mdm:member:export')")
    @ApiAccessLog(operateType = EXPORT)
    public void exportExcel(@Validated MemberPageReqVO reqVO, HttpServletResponse response) throws IOException {
        reqVO.setPageSize(PageParam.PAGE_SIZE_NONE);
        List<MemberDO> list = memberService.getMemberPage(reqVO).getList();
        ExcelUtils.write(response, "会员数据.xls", "数据", MemberRespVO.class,
                BeanUtils.toBean(list, MemberRespVO.class));
    }

    @GetMapping("/get-import-template")
    @Operation(summary = "获得导入模板")
    public void getImportTemplate(HttpServletResponse response) throws IOException {
        List<MemberImportExcelVO> list = Arrays.asList(
                MemberImportExcelVO.builder().customerId("C001").memberType(1).jtMemberNo("JT001")
                        .sinopecCardNo("SH001").linkMethod("13800138000").memberLevel("A").status(1).build()
        );
        ExcelUtils.write(response, "会员导入模板.xls", "数据", MemberImportExcelVO.class, list);
    }

    @PostMapping("/import")
    @Operation(summary = "导入会员")
    @Parameter(name = "file", description = "Excel 文件", required = true)
    @Parameter(name = "updateSupport", description = "是否支持更新，默认为 false", example = "true")
    @PreAuthorize("@ss.hasPermission('mdm:member:import')")
    public CommonResult<MemberImportRespVO> importExcel(@RequestParam("file") MultipartFile file,
                                                         @RequestParam(value = "updateSupport", required = false, defaultValue = "false") Boolean updateSupport) throws Exception {
        List<MemberImportExcelVO> list = ExcelUtils.read(file, MemberImportExcelVO.class);
        return success(memberService.importMemberList(list, updateSupport));
    }

}
