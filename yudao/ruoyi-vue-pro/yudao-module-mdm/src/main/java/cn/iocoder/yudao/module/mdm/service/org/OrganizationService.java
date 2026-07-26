package cn.iocoder.yudao.module.mdm.service.org;

import cn.iocoder.yudao.module.mdm.controller.admin.org.vo.OrganizationListReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.org.vo.OrganizationSaveReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.org.OrganizationDO;

import jakarta.validation.Valid;
import java.util.List;

public interface OrganizationService {

    Long createOrganization(@Valid OrganizationSaveReqVO createReqVO);

    void updateOrganization(@Valid OrganizationSaveReqVO updateReqVO);

    void deleteOrganization(Long id);

    OrganizationDO getOrganization(Long id);

    List<OrganizationDO> getOrganizationList(OrganizationListReqVO reqVO);

    List<OrganizationDO> getOrganizationSimpleList();

}
