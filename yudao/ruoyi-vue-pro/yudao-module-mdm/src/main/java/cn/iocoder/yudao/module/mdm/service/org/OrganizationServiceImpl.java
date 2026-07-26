package cn.iocoder.yudao.module.mdm.service.org;

import cn.iocoder.yudao.module.mdm.controller.admin.org.vo.OrganizationListReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.org.vo.OrganizationSaveReqVO;
import org.springframework.util.StringUtils;
import cn.iocoder.yudao.module.mdm.convert.org.OrganizationConvert;
import cn.iocoder.yudao.module.mdm.dal.dataobject.org.OrganizationDO;
import cn.iocoder.yudao.module.mdm.dal.mysql.org.OrganizationMapper;
import jakarta.annotation.Resource;
import org.springframework.stereotype.Service;
import org.springframework.validation.annotation.Validated;

import java.util.List;

import static cn.iocoder.yudao.framework.common.exception.util.ServiceExceptionUtil.exception;
import static cn.iocoder.yudao.module.mdm.enums.ErrorCodeConstants.*;

@Service
@Validated
public class OrganizationServiceImpl implements OrganizationService {

    @Resource
    private OrganizationMapper organizationMapper;

    @Override
    public Long createOrganization(OrganizationSaveReqVO createReqVO) {
        // 校验编码唯一
        validateCodeUnique(null, createReqVO.getCode());
        // 校验上级编码（非根节点必须填写）
        validateParentCodeRequired(createReqVO.getLevel(), createReqVO.getParentCode());
        validateParentCode(null, createReqVO.getParentCode());
        // 转换并插入
        OrganizationDO organization = OrganizationConvert.INSTANCE.convert(createReqVO);
        organizationMapper.insert(organization);
        return organization.getId();
    }

    @Override
    public void updateOrganization(OrganizationSaveReqVO updateReqVO) {
        // 校验存在
        validateOrganizationExists(updateReqVO.getId());
        // 校验编码唯一
        validateCodeUnique(updateReqVO.getId(), updateReqVO.getCode());
        // 校验上级编码（非根节点必须填写）
        validateParentCodeRequired(updateReqVO.getLevel(), updateReqVO.getParentCode());
        validateParentCode(updateReqVO.getId(), updateReqVO.getParentCode());
        // 转换并更新
        OrganizationDO updateObj = OrganizationConvert.INSTANCE.convert(updateReqVO);
        organizationMapper.updateById(updateObj);
    }

    @Override
    public void deleteOrganization(Long id) {
        // 校验存在
        validateOrganizationExists(id);
        // 校验是否有子节点
        if (organizationMapper.selectCountByParentId(id) > 0) {
            throw exception(ORG_EXISTS_CHILDREN);
        }
        organizationMapper.deleteById(id);
    }

    @Override
    public OrganizationDO getOrganization(Long id) {
        return organizationMapper.selectById(id);
    }

    @Override
    public List<OrganizationDO> getOrganizationList(OrganizationListReqVO reqVO) {
        return organizationMapper.selectList(reqVO);
    }

    @Override
    public List<OrganizationDO> getOrganizationSimpleList() {
        return organizationMapper.selectList();
    }

    private void validateOrganizationExists(Long id) {
        if (organizationMapper.selectById(id) == null) {
            throw exception(ORG_NOT_EXISTS);
        }
    }

    private void validateParentCode(Long id, String parentCode) {
        if (!StringUtils.hasText(parentCode)) {
            return; // 顶层组织无上级编码
        }
        OrganizationDO parent = organizationMapper.selectByCode(parentCode);
        if (parent == null) {
            throw exception(ORG_PARENT_NOT_EXISTS, parentCode);
        }
        if (id != null && parent.getId().equals(id)) {
            throw exception(ORG_PARENT_SELF);
        }
    }

    private void validateParentCodeRequired(Integer level, String parentCode) {
        if (level != null && level > 1 && !StringUtils.hasText(parentCode)) {
            throw exception(ORG_PARENT_CODE_REQUIRED);
        }
    }

    private void validateCodeUnique(Long id, String code) {
        OrganizationDO existing = organizationMapper.selectByCode(code);
        if (existing != null && !existing.getId().equals(id)) {
            throw exception(ORG_CODE_DUPLICATE, code);
        }
    }

}
