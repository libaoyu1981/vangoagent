package cn.iocoder.yudao.module.mdm.dal.mysql.stationtag;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.mybatis.core.mapper.BaseMapperX;
import cn.iocoder.yudao.framework.mybatis.core.query.LambdaQueryWrapperX;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagdefine.vo.StationTagDefinePageReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag.StationTagDefineDO;
import org.apache.ibatis.annotations.Mapper;

import java.util.List;

@Mapper
public interface StationTagDefineMapper extends BaseMapperX<StationTagDefineDO> {

    default PageResult<StationTagDefineDO> selectPage(StationTagDefinePageReqVO reqVO) {
        return selectPage(reqVO, new LambdaQueryWrapperX<StationTagDefineDO>()
                .eqIfPresent(StationTagDefineDO::getCategoryId, reqVO.getCategoryId())
                .likeIfPresent(StationTagDefineDO::getTagKey, reqVO.getTagKey())
                .likeIfPresent(StationTagDefineDO::getTagName, reqVO.getTagName())
                .eqIfPresent(StationTagDefineDO::getDataType, reqVO.getDataType())
                .eqIfPresent(StationTagDefineDO::getStatus, reqVO.getStatus())
                .orderByAsc(StationTagDefineDO::getSort));
    }

    default StationTagDefineDO selectByTagKey(String tagKey) {
        return selectOne(StationTagDefineDO::getTagKey, tagKey);
    }

    default Long selectCountByCategoryId(Long categoryId) {
        return selectCount(StationTagDefineDO::getCategoryId, categoryId);
    }

    default List<StationTagDefineDO> selectListByStatus(Integer status) {
        return selectList(StationTagDefineDO::getStatus, status);
    }

}
