package cn.iocoder.yudao.module.mdm.convert.org;

import cn.iocoder.yudao.module.mdm.controller.admin.org.vo.OrganizationRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.org.vo.OrganizationSaveReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.org.vo.OrganizationSimpleRespVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.org.OrganizationDO;
import org.mapstruct.Mapper;
import org.mapstruct.factory.Mappers;

import java.util.List;

@Mapper
public interface OrganizationConvert {

    OrganizationConvert INSTANCE = Mappers.getMapper(OrganizationConvert.class);

    OrganizationDO convert(OrganizationSaveReqVO bean);

    OrganizationRespVO convert(OrganizationDO bean);

    List<OrganizationRespVO> convertList(List<OrganizationDO> list);

    OrganizationSimpleRespVO convertSimple(OrganizationDO bean);

    List<OrganizationSimpleRespVO> convertSimpleList(List<OrganizationDO> list);

}
