package cn.iocoder.yudao.module.mdm.dal.mysql.org;

import cn.iocoder.yudao.framework.mybatis.core.mapper.BaseMapperX;
import cn.iocoder.yudao.framework.mybatis.core.query.LambdaQueryWrapperX;
import cn.iocoder.yudao.module.mdm.controller.admin.org.vo.OrganizationListReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.org.OrganizationDO;
import org.apache.ibatis.annotations.Mapper;

import java.util.List;

@Mapper
public interface OrganizationMapper extends BaseMapperX<OrganizationDO> {

    default List<OrganizationDO> selectList(OrganizationListReqVO reqVO) {
        return selectList(new LambdaQueryWrapperX<OrganizationDO>()
                .likeIfPresent(OrganizationDO::getName, reqVO.getName())
                .likeIfPresent(OrganizationDO::getCode, reqVO.getCode())
                .eqIfPresent(OrganizationDO::getStatus, reqVO.getStatus())
                .orderByAsc(OrganizationDO::getSort));
    }

    default OrganizationDO selectByCode(String code) {
        return selectOne(OrganizationDO::getCode, code);
    }

    default OrganizationDO selectByName(String name) {
        return selectOne(OrganizationDO::getName, name);
    }

    default Long selectCountByParentId(Long parentId) {
        return selectCount(OrganizationDO::getParentId, parentId);
    }

}
