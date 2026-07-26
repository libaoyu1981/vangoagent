package cn.iocoder.yudao.module.mdm.service.member;

import cn.hutool.core.collection.CollUtil;
import cn.hutool.core.util.StrUtil;
import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.common.util.object.BeanUtils;
import cn.iocoder.yudao.module.mdm.controller.admin.member.vo.MemberImportExcelVO;
import cn.iocoder.yudao.module.mdm.controller.admin.member.vo.MemberImportRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.member.vo.MemberPageReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.member.vo.MemberSaveReqVO;
import cn.iocoder.yudao.module.mdm.convert.member.MemberConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.member.MemberDO;
import cn.iocoder.yudao.module.mdm.dal.mysql.member.MemberMapper;
import jakarta.annotation.Resource;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;
import org.springframework.validation.annotation.Validated;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

import static cn.iocoder.yudao.framework.common.exception.util.ServiceExceptionUtil.exception;
import static cn.iocoder.yudao.module.mdm.enums.ErrorCodeConstants.*;

@Service("mdmMemberServiceImpl")
@Validated
public class MemberServiceImpl implements MemberService {

    @Resource
    private MemberMapper memberMapper;

    @Override
    public Long createMember(MemberSaveReqVO createReqVO) {
        validateCustomerIdUnique(null, createReqVO.getCustomerId());
        validateDualMembership(createReqVO.getMemberType(), createReqVO.getJtMemberNo(), createReqVO.getSinopecCardNo());
        MemberDO member = MemberConvert.INSTANCE.convert(createReqVO);
        memberMapper.insert(member);
        return member.getId();
    }

    @Override
    public void updateMember(MemberSaveReqVO updateReqVO) {
        validateExists(updateReqVO.getId());
        validateCustomerIdUnique(updateReqVO.getId(), updateReqVO.getCustomerId());
        validateDualMembership(updateReqVO.getMemberType(), updateReqVO.getJtMemberNo(), updateReqVO.getSinopecCardNo());
        MemberDO updateObj = MemberConvert.INSTANCE.convert(updateReqVO);
        memberMapper.updateById(updateObj);
    }

    @Override
    public void deleteMember(Long id) {
        validateExists(id);
        memberMapper.deleteById(id);
    }

    @Override
    public void deleteMemberList(List<Long> ids) {
        memberMapper.deleteBatchIds(ids);
    }

    @Override
    public MemberDO getMember(Long id) {
        return memberMapper.selectById(id);
    }

    @Override
    public PageResult<MemberDO> getMemberPage(MemberPageReqVO pageReqVO) {
        return memberMapper.selectPage(pageReqVO);
    }

    @Override
    public List<MemberDO> getMemberSimpleList() {
        return memberMapper.selectList();
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public MemberImportRespVO importMemberList(List<MemberImportExcelVO> importList, boolean updateSupport) {
        if (CollUtil.isEmpty(importList)) {
            throw exception(MEMBER_IMPORT_LIST_IS_EMPTY);
        }

        MemberImportRespVO respVO = MemberImportRespVO.builder()
                .createCustomerIds(new ArrayList<>())
                .updateCustomerIds(new ArrayList<>())
                .failureCustomerIds(new LinkedHashMap<>())
                .build();
        AtomicInteger index = new AtomicInteger(1);
        importList.forEach(importMember -> {
            int currentIndex = index.getAndIncrement();
            if (StrUtil.isBlank(importMember.getCustomerId())) {
                respVO.getFailureCustomerIds().put("第 " + currentIndex + " 行", "客户编号不能为空");
                return;
            }

            MemberDO existMember = memberMapper.selectByCustomerId(importMember.getCustomerId());
            if (existMember == null) {
                MemberDO member = BeanUtils.toBean(importMember, MemberDO.class);
                memberMapper.insert(member);
                respVO.getCreateCustomerIds().add(importMember.getCustomerId());
                return;
            }
            if (!updateSupport) {
                respVO.getFailureCustomerIds().put(importMember.getCustomerId(), "客户编号已存在");
                return;
            }
            MemberDO updateMember = BeanUtils.toBean(importMember, MemberDO.class);
            updateMember.setId(existMember.getId());
            memberMapper.updateById(updateMember);
            respVO.getUpdateCustomerIds().add(importMember.getCustomerId());
        });
        return respVO;
    }

    private void validateExists(Long id) {
        if (memberMapper.selectById(id) == null) {
            throw exception(MEMBER_NOT_EXISTS);
        }
    }

    private void validateDualMembership(Integer memberType, String jtMemberNo, String sinopecCardNo) {
        if (Integer.valueOf(1).equals(memberType)) {
            if (!StringUtils.hasText(jtMemberNo) || !StringUtils.hasText(sinopecCardNo)) {
                throw exception(MEMBER_DUAL_MEMBERSHIP_INCOMPLETE);
            }
        }
    }

    private void validateCustomerIdUnique(Long id, String customerId) {
        MemberDO existing = memberMapper.selectByCustomerId(customerId);
        if (existing != null && !existing.getId().equals(id)) {
            throw exception(MEMBER_CUSTOMER_ID_DUPLICATE, customerId);
        }
    }

}
