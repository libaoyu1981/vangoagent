package cn.iocoder.yudao.module.mdm.dal.mysql.stationtag;

import cn.iocoder.yudao.framework.mybatis.core.mapper.BaseMapperX;
import cn.iocoder.yudao.framework.mybatis.core.query.LambdaQueryWrapperX;
import cn.iocoder.yudao.module.mdm.controller.admin.stationtagcategory.vo.StationTagCategoryListReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.stationtag.StationTagCategoryDO;
import org.apache.ibatis.annotations.Mapper;

import java.util.List;

@Mapper
public interface StationTagCategoryMapper extends BaseMapperX<StationTagCategoryDO> {

    default List<StationTagCategoryDO> selectList(StationTagCategoryListReqVO reqVO) {
        return selectList(new LambdaQueryWrapperX<StationTagCategoryDO>()
                .likeIfPresent(StationTagCategoryDO::getName, reqVO.getName())
                .eqIfPresent(StationTagCategoryDO::getStatus, reqVO.getStatus())
                .orderByAsc(StationTagCategoryDO::getSort));
    }

    default StationTagCategoryDO selectByCode(String code) {
        return selectOne(StationTagCategoryDO::getCode, code);
    }

}
