package cn.iocoder.yudao.module.mdm.service.member;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.member.vo.MemberImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.member.vo.MemberImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.member.vo.MemberPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.member.vo.MemberSaveReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.member.MemberDO;

import jakarta.validation.Valid;
import java.util.List;

public interface MemberService {

    Long createMember(@Valid MemberSaveReqVO createReqVO);

    void updateMember(@Valid MemberSaveReqVO updateReqVO);

    void deleteMember(Long id);

    void deleteMemberList(List<Long> ids);

    MemberDO getMember(Long id);

    PageResult<MemberDO> getMemberPage(MemberPageReqVO pageReqVO);

    List<MemberDO> getMemberSimpleList();

    MemberImportRespVO importMemberList(List<MemberImportExcelVO> importList, boolean updateSupport);

}
